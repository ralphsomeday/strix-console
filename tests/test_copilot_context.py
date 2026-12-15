"""0.14.10: Copilot knows where the operator is, like CopilotKit's readables and actions. Each page shares what it shows
(an assessment's status, limits and progress; a finding; the findings list) and the actions it offers. The agent gets that
in its instructions on every run, can open pages, and proposes page actions as cards the operator clicks."""
import os,sys,pathlib,asyncio,json,base64,time,types
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
from pydantic_ai.models.function import FunctionModel, AgentInfo
from pydantic_ai.messages import ModelResponse, TextPart
STATE={'route':'/app/assessments/'+'a'*32,'page':'Assessment',
 'view':{'kind':'assessment','title':'https://app.example.test','data':{'status':'running','max_turns':1000,'budget_usd':50,'spent_usd':1.92,'password':'hunter2','progress':{'steps':{'Broker Mapper':66}}}},
 'actions':[{'name':'raise_budget','label':'Raise the budget','args':{'budget_usd':'number above the current budget, at most the ceiling'}},{'name':'stop_assessment','label':'Stop this assessment'}],
 'form':None,'environments':[]}
seen={}
def reply(messages, info: AgentInfo):
 seen['instructions']=info.instructions or '';seen['tools']=sorted(t.name for t in info.function_tools)
 return ModelResponse(parts=[TextPart('Max steps per agent is 1,000.')])
async def streamed(messages, info):
 yield reply(messages,info).parts[0].content
def unit():
 from app import copilot
 deps=copilot.Deps(subject='one',workspace_id='default',hosts=['app.example.test'],budget_ceiling=50,max_minutes=240,max_turns=5000,state=STATE)
 ctx=types.SimpleNamespace(deps=deps)
 text=copilot.where_we_are(ctx)
 for s in ('Assessment','/app/assessments/','"max_turns": 1000','"spent_usd": 1.92','raise_budget','stop_assessment','Broker Mapper','propose_page_action'):assert s in text,(s,text)
 assert 'hunter2' not in text,'secrets never reach the model'
 assert len(text)<=12000
 big=dict(STATE,view={'kind':'findings','title':'x','data':{'items':[{'title':'t'*1500} for _ in range(40)]}})
 assert len(copilot.where_we_are(types.SimpleNamespace(deps=copilot.Deps(subject='one',workspace_id='d',hosts=[],budget_ceiling=1,max_minutes=1,max_turns=1,state=big))))<=12000,'clipped'
 page=copilot.current_page(ctx);assert page['view']['data']['max_turns']==1000 and page['actions'][0]['name']=='raise_budget' and 'password' not in page['view']['data']
 empty=copilot.where_we_are(types.SimpleNamespace(deps=copilot.Deps(subject='one',workspace_id='default',hosts=[],budget_ceiling=1,max_minutes=1,max_turns=1)))
 assert 'no page context' in empty.lower()
 assert 'propose_page_action' in copilot.INSTRUCTIONS and 'navigate_to' in copilot.INSTRUCTIONS
async def end_to_end():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.common import database
   from app.web import create_app
   import app.copilot as copilot
   app=create_app()
   with database() as c:c.execute('INSERT INTO sessions VALUES (?,?,?,?)',('one','one','csrf-one',time.time()+900))
   cookie=TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':'one'}).encode())).decode()
   async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c:
    c.cookies.set('strix_session',cookie);h={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-one','Accept':'text/event-stream'}
    assert (await c.post('/api/settings/llm/connections',headers=h,json={'name':'Mine','provider':'openrouter','model':'openrouter/z-ai/glm-5.3','api_key':'k'*24})).status_code==200
    run={'threadId':'t1','runId':'r1','state':STATE,'context':[],'forwardedProps':{},'messages':[{'id':'m1','role':'user','content':'What are the max steps in this assessment?'}],
         'tools':[{'name':'navigate_to','description':'Open a page','parameters':{'type':'object','properties':{'path':{'type':'string'}}}},{'name':'propose_page_action','description':'Propose an action','parameters':{'type':'object','properties':{'name':{'type':'string'}}}}]}
    with patch.object(copilot,'build_model',lambda conn,key:FunctionModel(reply,stream_function=streamed)):
     r=await c.post('/api/copilot',json=run,headers=h)
    assert r.status_code==200,r.text[:300]
    assert '"max_turns": 1000' in seen['instructions'] and 'hunter2' not in seen['instructions'],'the page reaches the model on every run, without secrets'
    assert {'navigate_to','propose_page_action'}<=set(seen['tools']),seen['tools']
def frontend():
 src=(R/'frontend/src/main.jsx').read_text();cop=(R/'frontend/src/copilot.jsx').read_text()+(R/'frontend/src/copilot-tools.js').read_text();br=(R/'frontend/src/bridge.js').read_text()
 assert 'export function useCopilotView' in br and 'export function useCopilotActions' in br and 'export function useCopilotDetail' in br
 assert "name:'navigate_to'" in cop and "name:'propose_page_action'" in cop and "startsWith('/app/')" in cop,'opens app pages only'
 assert 'function PageActionCard' in cop,'page actions are cards the operator clicks'
 for kind in ("useCopilotView('assessment'","useCopilotView('finding'","useCopilotView('findings'","useCopilotView('assessments'"):assert kind in src,kind
 for a in ("name:'raise_budget'","name:'stop_assessment'","name:'set_finding_status'"):assert a in src,a
 assert "useCopilotView('finding',d?.title||'',d?" in src and "},{overlay:true});" in src and src.count('{overlay:true}')>=2,'a dialog ranks above its page whatever order they mount in'
 assert 'x.overlay' in br,'the bridge ranks overlays first'
 assert "params.get('open')" in src,'a finding opens from the URL, so navigate_to can open it'
unit();asyncio.run(end_to_end());frontend()
print('Passed: Copilot sees the page it is on, opens pages, and proposes page actions for the operator to click.')
