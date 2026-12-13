"""Bounded provider access/billing probe; never sends target or repository data."""
from urllib.parse import quote
import httpx
from fastapi import HTTPException

async def check_model(provider, model, key, options=None):
    model = model.removeprefix(provider + "/")
    headers = {"Authorization": "Bearer " + key}
    prompt = "Reply OK."
    if provider == "azure":
        from .provider_options import azure_options
        options=azure_options((options or {}).get("endpoint",""),(options or {}).get("api_version",""))
        url=options["endpoint"]+"/openai/deployments/"+quote(model,safe="")+"/chat/completions?api-version="+options["api_version"]
        headers={"api-key":key}
        body={"messages":[{"role":"user","content":prompt}],"max_completion_tokens":16}
    elif provider == "openai":
        url = "https://api.openai.com/v1/responses"
        body = {"model": model, "input": prompt, "max_output_tokens": 16, "store": False}
    elif provider == "anthropic":
        url = "https://api.anthropic.com/v1/messages"
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        body = {"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 16}
    elif provider == "gemini":
        url = "https://generativelanguage.googleapis.com/v1beta/models/" + quote(model.removeprefix("models/"), safe="") + ":generateContent"
        headers = {"x-goog-api-key": key}
        body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"maxOutputTokens": 16}}
    else:
        urls = {"openrouter": "https://openrouter.ai/api/v1/chat/completions", "vercel_ai_gateway": "https://ai-gateway.vercel.sh/v1/chat/completions", "deepseek": "https://api.deepseek.com/chat/completions", "moonshot": "https://api.moonshot.ai/v1/chat/completions"}
        if provider not in urls:
            raise HTTPException(422, "Choose a supported provider")
        url = urls[provider]
        body = {"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 16, "stream": False}
    try:
        async with httpx.AsyncClient(timeout=30, trust_env=False, follow_redirects=False) as client:
            response = await client.post(url, headers=headers, json=body)
    except httpx.HTTPError:
        raise HTTPException(503, "Model access check could not reach the provider. Assessment not started; try again shortly.") from None
    if response.is_success:
        return {"message": "Model accepted a small test request. Billing access works now; remaining balance and full-scan cost cannot be guaranteed.", "billing_access": "accepted", "remaining_credit": None}
    # Never reflect provider text, request payloads or credentials into the UI/logs.
    error = ""
    try:
        detail = response.json().get("error", {})
        if isinstance(detail, dict):
            error = str(detail.get("code", "")) + " " + str(detail.get("type", "")) + " " + str(detail.get("message", ""))
    except (ValueError, AttributeError):
        pass
    if response.status_code == 402 or any(t in error.lower() for t in ("insufficient_quota", "credit_balance_exhausted", "organization_usage_limit_exceeded", "credit balance", "insufficient balance", "insufficient credits")):
        message = "Provider credits are exhausted or its spending limit was reached. Add credit or adjust billing with your provider, then retry. Assessment not started."
    elif response.status_code == 429:
        message = "The provider is rate-limiting this key. Wait and retry. Assessment not started."
    elif response.status_code == 401:
        message = "The provider rejected the API key. Update your connection. Assessment not started."
    elif response.status_code in (403, 404):
        message = "This key cannot access the selected model. Check model permissions and any security-testing access requirements. Assessment not started."
    else:
        message = "The selected model did not accept the bounded access check. Check the model ID, API compatibility and provider status. Assessment not started."
    # 503 for causes that pass on their own (rate limit, provider outage) so a schedule retries; 409 for what a person must fix.
    passing = response.status_code >= 500 or (response.status_code == 429 and "credits" not in message)
    raise HTTPException(503 if passing else 409, message)
