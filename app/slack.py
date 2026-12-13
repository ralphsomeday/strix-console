"""Post to a Slack incoming webhook. Only https://hooks.slack.com/services/… is ever called."""
import httpx

from .integrations import IntegrationError, valid_slack_url

LASTING = ("no_service", "invalid_token", "channel_not_found", "channel_is_archived", "no_team", "team_disabled", "action_prohibited")


async def post(url: str, message: dict) -> None:
    if not valid_slack_url(url):
        raise IntegrationError("This isn't a Slack incoming webhook URL", lasting=True)
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
            r = await client.post(url, json=message)
    except httpx.HTTPError:
        raise IntegrationError("Could not reach Slack", lasting=False) from None
    if r.status_code == 200:
        return
    reason = r.text.strip()[:60] if r.text.strip() in LASTING + ("invalid_payload",) else f"HTTP {r.status_code}"
    if r.status_code in (403, 404, 410) or r.text.strip() in LASTING:
        raise IntegrationError(f"Slack refused the webhook ({reason}); reconnect Slack", lasting=True)
    if r.status_code == 400:
        raise IntegrationError(f"Slack refused the message ({reason})", lasting=False, rejected=True)
    raise IntegrationError(f"Slack is unavailable ({reason})", lasting=False)
