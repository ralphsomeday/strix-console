import asyncio,json,sys
from pathlib import Path
from unittest.mock import patch
import httpx
from fastapi import HTTPException
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.provider_preflight import check_model
async def main():
 real=httpx.AsyncClient;seen=[];status=200;error={}
 def remote(req):
  seen.append(req);return httpx.Response(status,json=error)
 def mock(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
 with patch('app.provider_preflight.httpx.AsyncClient',mock):
  for provider in ['openai','anthropic','gemini','openrouter','vercel_ai_gateway','deepseek','moonshot']:
   assert (await check_model(provider,provider+'/test-model','fake-test-key'))['billing_access']=='accepted'
   req=seen[-1];body=json.loads(req.content)
   assert req.method=='POST' and req.url.scheme=='https'
   assert any(body.get(k)==16 for k in ['max_output_tokens','max_tokens']) or body.get('generationConfig',{}).get('maxOutputTokens')==16
   assert 'target' not in body and 'repository' not in body
  assert (await check_model('azure','azure/custom-deployment','fake-test-key',{'endpoint':'https://example.openai.azure.com','api_version':'2024-10-21'}))['billing_access']=='accepted'
  assert seen[-1].url.host=='example.openai.azure.com' and seen[-1].headers['api-key']=='fake-test-key'
  assert json.loads(seen[-1].content)['max_completion_tokens']==16
  status=429;error={'error':{'code':'credit_balance_exhausted','message':'SECRET-DO-NOT-REFLECT'}}
  try:await check_model('openai','openai/test-model','fake-test-key');raise AssertionError('Quota accepted')
  except HTTPException as e:assert e.status_code==409 and 'credits' in e.detail and 'SECRET' not in e.detail
  status=429;error={'error':{'code':'rate_limit_exceeded'}}
  try:await check_model('openai','test-model','fake-test-key');raise AssertionError('Rate limit accepted')
  except HTTPException as e:assert 'rate-limiting' in e.detail and e.status_code==503,'a rate limit passes: 503, so schedules retry'
  status=502;error={}
  try:await check_model('openai','test-model','fake-test-key');raise AssertionError('Outage accepted')
  except HTTPException as e:assert e.status_code==503,'a provider outage passes'
  status=401
  try:await check_model('openai','test-model','fake-test-key');raise AssertionError('Bad key accepted')
  except HTTPException as e:assert e.status_code==409 and 'rejected the API key' in e.detail
 def down(*a,**kw):
  def fail(req):raise httpx.ConnectError('down',request=req)
  kw['transport']=httpx.MockTransport(fail);return real(*a,**kw)
 with patch('app.provider_preflight.httpx.AsyncClient',down):
  try:await check_model('openai','test-model','fake-test-key');raise AssertionError('Unreachable accepted')
  except HTTPException as e:assert e.status_code==503 and 'could not reach' in e.detail
 print('Passed: seven bounded provider probes, quota/rate-limit distinction, secret-safe errors. No real provider requests.')
asyncio.run(main())
