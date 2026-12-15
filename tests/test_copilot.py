"""0.11.x: the assessment copilot — a Pydantic AI agent served over AG-UI from the Console, using the operator's own model key.
It reads the workspace (scope, ceilings, applications, personas without secrets) and proposes drafts through browser tools;
it never saves or starts anything itself."""
import os,sys,pathlib,asyncio,json,base64,time
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
from pydantic_ai.models.function import FunctionModel, AgentInfo, DeltaToolCall
from pydantic_ai.messages import ModelResponse, ToolCallPart, TextPart, ToolReturnPart
PW='Buyer-Pass-12345'
seen={}
def scripted(messages, info: AgentInfo):
 seen['tools']=sorted(t.name for t in info.function_tools)+sorted(t.name for t in info.output_tools)
 returns=[p for m in messages for p in getattr(m,'parts',[]) if isinstance(p,ToolReturnPart)]
 if not returns:
  return ModelResponse(parts=[ToolCallPart('workspace_overview',{})])
 if len(returns)==1:
  seen['overview']=returns[0].content
  return ModelResponse(parts=[ToolCallPart('check_environment_draft',{'draft':{'application':'Acme Shop','environment':'Staging','targets':['https://evil.example/','http://localhost/'],'personas':['buyer-a','ghost'],'mode':'deep','budget_usd':50,'timeout_minutes':90,'max_turns':800,'skills':['vulnerabilities/idor'],'instructions':'Try to read another buyer\'s saved searches.'}})])
 if len(returns)==2:
  seen['check']=returns[1].content
  return ModelResponse(parts=[ToolCallPart('propose_environment',{'application':'Acme Shop','environment':'Staging','targets':['http://localhost/']})])
 return ModelResponse(parts=[TextPart('done')])
async def streamed(messages, info):
 resp=scripted(messages,info)
 for i,part in enumerate(resp.parts):
  if isinstance(part,ToolCallPart):yield {i:DeltaToolCall(name=part.tool_name,json_args=json.dumps(part.args),tool_call_id='c%d'%len(messages))}
  else:yield part.content
async def main():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.common import database
   from app.web import create_app
   import app.copilot as copilot
   app=create_app()
   with database() as c:
    for i in ['one','two']:c.execute('INSERT INTO sessions VALUES (?,?,?,?)',(i,i,'csrf-'+i,time.time()+900))
   def cookie(i):return TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':i}).encode())).decode()
   async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c, httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as two:
    c.cookies.set('strix_session',cookie('one'));two.cookies.set('strix_session',cookie('two'))
    h={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-one','Accept':'text/event-stream'}
    run={'threadId':'t1','runId':'r1','state':{},'context':[],'forwardedProps':{},'messages':[{'id':'m1','role':'user','content':'Test Acme Shop staging as two buyers'}],
         'tools':[{'name':'propose_environment','description':'Show a draft environment with Save and Run buttons','parameters':{'type':'object','properties':{'application':{'type':'string'},'environment':{'type':'string'},'targets':{'type':'array','items':{'type':'string'}}},'required':['application','environment','targets']}}]}
    assert (await c.post('/api/copilot',json=run,headers={'Origin':'http://localhost:8787'})).status_code==403,'CSRF required'
    r=await c.post('/api/copilot',json=run,headers=h);assert r.status_code==409 and 'model connection' in r.text,r.text
    assert (await c.post('/api/settings/llm/connections',headers=h,json={'name':'Mine','provider':'openrouter','model':'openrouter/z-ai/glm-5.3','api_key':'k'*24})).status_code==200
    assert (await c.post('/api/personas',headers=h,json={'name':'buyer-a','role':'Buyer','description':'One saved search','login_url':'http://localhost/login','username':'b@example.test','login_method':'password','password':PW})).status_code==200
    built={}
    def fake_model(connection,key):built.update(model=connection['model'],key=key);return FunctionModel(scripted,stream_function=streamed)
    with patch.object(copilot,'build_model',fake_model):
     r=await c.post('/api/copilot',json=run,headers=h)
    assert r.status_code==200 and r.headers['content-type'].startswith('text/event-stream'),r.text[:300]
    assert built=={'model':'openrouter/z-ai/glm-5.3','key':'k'*24},'the operator\'s own default connection'
    assert {'workspace_overview','check_environment_draft','propose_environment'}<=set(seen['tools']),seen['tools']
    o=seen['overview'];text=json.dumps(o)
    assert o['scope']['hosts']==['localhost'] and o['scope']['budget_ceiling_usd']==1 and [p['name'] for p in o['personas']]==['buyer-a'] and PW not in text and 'sealed' not in text
    ch=seen['check'];problems=' '.join(ch['problems'])
    assert 'evil.example' in problems and 'ghost' in problems and 'budget' in problems.lower(),ch
    events=[json.loads(l[5:]) for l in r.text.splitlines() if l.startswith('data:')]
    starts=[e for e in events if e['type']=='TOOL_CALL_START']
    assert [e['toolCallName'] for e in starts][-1]=='propose_environment' and events[-1]['type']=='RUN_FINISHED',[e['type'] for e in events]
    # 0.13.3: the operator can pick another of their own connections for the copilot, never someone else's
    r2=await c.post('/api/settings/llm/connections',headers=h,json={'name':'Second','provider':'openrouter','model':'openrouter/anthropic/claude-sonnet-5.5','api_key':'q'*24});assert r2.status_code==200,r2.text;second=r2.json()['id']
    built.clear()
    with patch.object(copilot,'build_model',fake_model):
     r=await c.post('/api/copilot',json=run|{'runId':'r2'},headers=h|{'X-Copilot-Connection':second})
    assert r.status_code==200 and built=={'model':'openrouter/anthropic/claude-sonnet-5.5','key':'q'*24},built
    h2={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-two','Accept':'text/event-stream'}
    assert (await two.post('/api/copilot',json=run,headers=h2|{'X-Copilot-Connection':second})).status_code==404,'another operator\'s connection'
    # it saved and started nothing by itself
    assert (await c.get('/api/applications')).json()==[]
asyncio.run(main())
ui=(R/'frontend'/'src'/'copilot.jsx').read_text()+(R/'frontend'/'src'/'copilot-tools.js').read_text();main=(R/'frontend'/'src'/'main.jsx').read_text()
assert "import {HttpAgent} from '@ag-ui/client'" in ui and "url:'/api/copilot'" in ui and "'X-CSRF-Token':user.csrf" in ui
assert "name:'propose_environment'" in ui and "name:'propose_persona'" in ui and not any(k in ui.split("name:'propose_persona'")[1] for k in ('password:{','totp_secret:{','session_token:{')),'the copilot never asks for secrets'
# 0.13: a side panel on every page (sidebar link and Cmd/Ctrl+K), not a page of its own; it fills the open form, never secrets
assert "lazy(()=>import('./copilot.jsx'))" in main and '<CopilotPanel' in main and "e.key.toLowerCase()==='k'" in main and 'path="copilot" element={<OpenCopilot/>}' in main
assert "{name:'fill_environment_form'" in ui and "{name:'fill_plan_form'" in ui and "{name:'fill_persona_form'" in ui and 'pageState()' in ui
assert not any(k in ui.split("{name:'fill_persona_form'")[1].split("]}")[0] for k in ('password:{','totp_secret:{','session_token:{')),'the copilot never fills secrets'
assert all(f"'{k}'" in (R/'frontend'/'src'/'bridge.js').read_text().split('SECRET=new Set([')[1].split(']')[0] for k in ('password','totp_secret','session_token')),'secret fields never leave the page'
assert 'X-Copilot-Connection' in ui and 'copilot-model' in ui and "localStorage.getItem('strix-copilot-connection')" in ui,'a connection picker in the panel'
assert '@copilotkit' not in (R/'frontend'/'package.json').read_text(),'no CopilotKit Enterprise-tier dependency without a licence decision'
print('Passed: the copilot runs on the operator\'s key, sees scope without secrets, checks drafts, and only proposes.')
