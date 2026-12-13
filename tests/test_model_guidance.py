import asyncio,sys,base64
from pathlib import Path
from unittest.mock import patch
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app.model_guidance as g
async def main():
 real=httpx.AsyncClient;seen=[]
 def remote(req):
  seen.append(req)
  if req.url.path.endswith('/latest'):return httpx.Response(200,json={'tag_name':'v1.8.1'})
  if '/contents/' in req.url.path:return httpx.Response(200,json={'content':base64.b64encode('| Example (recommended) | OpenRouter | `openrouter/example/main` |\n| Flash | DeepSeek | `deepseek/flash` |'.encode()).decode()})
  if req.url.host=='cybench.github.io':return httpx.Response(200,text='Model,Count,End-to-End % Solved\nExample,40,52.5\n')
  raise AssertionError('Unexpected destination')
 def mock(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
 with patch('app.model_guidance.httpx.AsyncClient',mock):
  feed=await g.guidance();assert feed['available'] and len(feed['picks'])==2 and feed['benchmarks'][0]['tasks']==40
  assert feed['picks'][0]['category']=='recommended' and feed['picks'][1]['category']=='light'
  assert (await g.guidance())['fingerprint']==feed['fingerprint'] and len(seen)==3
 print('Passed: sourced recommendation/benchmark parsing, category labels and hourly caching.')
asyncio.run(main())
