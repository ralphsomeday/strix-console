"""0.13: applications, environments, personas and runs live in a workspace; a run uses its own workspace's scope."""
import os,sys,pathlib,asyncio,json,base64,time
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
CFG={'goal':'full','mode':'quick','budget_usd':.1,'timeout_minutes':1,'max_turns':200,'skills':[],'instructions':''}
PERSONA={'name':'customer-a','role':'Customer','description':'','avatar':'teal','login_url':'http://b.localhost/login','username':'a@example.test','login_method':'password','password':'Pass-12345'}
async def main():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.common import database
   from app.web import create_app
   app=create_app()
   from app.migrations import apply,WORKER_MIGRATIONS
   with database() as c:
    apply(c,'worker',WORKER_MIGRATIONS)
    c.execute('INSERT INTO sessions VALUES (?,?,?,?)',('one','one','csrf-one',time.time()+900))
   cookie=TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':'one'}).encode())).decode()
   real=httpx.AsyncClient;sent=[];n=[0]
   async def remote(req):
    if req.url.host=='worker.internal' and req.method=='POST' and req.url.path=='/jobs':
     sent.append((dict(req.headers),json.loads(req.content)));n[0]+=1;return httpx.Response(202,json={'id':f'{n[0]:032x}','status':'queued'})
    if req.url.host=='worker.internal':return httpx.Response(200,json={'ready':False,'fixture':False,'allowed_hosts':['localhost'],'max_budget_usd':1,'max_scan_minutes':240,'max_agent_turns':500})
    return httpx.Response(200,json={})
   def mock(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
   import app.web as web
   with patch.object(web.httpx,'AsyncClient',mock):
    async with real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c:
     c.cookies.set('strix_session',cookie);h={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-one'}
     assert (await c.post('/api/settings/llm/connections',headers=h,json={'name':'Mine','provider':'openai','model':'m1','api_key':'k'*24})).status_code==200
     B=(await c.post('/api/workspaces',headers=h,json={'name':'Project B'})).json()['id']
     assert (await c.put(f'/api/workspaces/{B}',headers=h,json={'name':'Project B','description':'','allowed_hosts':['b.localhost']})).status_code==200
     hb=h|{'X-Workspace':B}
     r=await c.post('/api/applications',headers=h,json={'name':'Shop'});assert r.status_code==200 and r.json()['workspace_id']=='default',r.text;a=r.json()['id']
     r=await c.post('/api/applications',headers=hb,json={'name':'Shop'});assert r.status_code==200 and r.json()['workspace_id']==B,'same name, other workspace';ab=r.json()['id']
     assert [x['id'] for x in (await c.get('/api/applications',headers={'X-Workspace':B})).json()]==[ab]
     assert [x['id'] for x in (await c.get('/api/applications')).json()]==[a]
     assert (await c.post('/api/applications',headers=hb,json={'name':'shop'})).status_code==409
     # an environment is checked against its application's workspace, not the tab's
     r=await c.post(f'/api/applications/{ab}/environments',headers=h,json={'name':'Staging','targets':['http://localhost/'],'run_config':CFG});assert r.status_code==422,r.text
     r=await c.post(f'/api/applications/{a}/environments',headers=hb,json={'name':'Staging','targets':['http://localhost/'],'run_config':CFG});assert r.status_code==200,r.text;e=r.json()['id']
     # personas are per workspace
     r=await c.post('/api/personas',headers=h,json=PERSONA);assert r.status_code==422,'b.localhost is outside default'
     r=await c.post('/api/personas',headers=hb,json=PERSONA);assert r.status_code==200,r.text;pb=r.json()['id']
     assert [p['id'] for p in (await c.get('/api/personas',headers={'X-Workspace':B})).json()]==[pb] and (await c.get('/api/personas')).json()==[]
     r=await c.put(f'/api/personas/{pb}',headers=hb,json=PERSONA|{'environment_id':e,'password':None})
     assert r.status_code==422 and 'workspace' in r.text,'a persona cannot move into another workspace'
     plan=(await c.post('/api/plans',headers=h,json={'name':'Quick','run_config':CFG})).json()['id']
     assert (await c.post(f'/api/environments/{e}/run',headers=hb,json={'plan_id':plan,'persona_ids':[pb]})).status_code==422,'persona outside the environment'
     # a tab on B runs A's environment: A's scope applies and the job lands in A's workspace
     r=await c.post(f'/api/environments/{e}/run',headers=hb,json={'plan_id':plan});assert r.status_code==202,r.text
     assert sent[-1][0]['x-workspace']=='default' and sent[-1][0]['x-approved-target']=='localhost'
     # an ad-hoc assessment uses the tab's workspace
     r=await c.post('/api/jobs',headers=hb,json={'targets':['http://localhost/'],'authorized':True,'budget_usd':.1,'timeout_minutes':1});assert r.status_code==403,r.text
     r=await c.post('/api/jobs',headers=hb,json={'targets':['http://b.localhost/'],'authorized':True,'budget_usd':.1,'timeout_minutes':1,'personas':[pb]});assert r.status_code==202,r.text
     assert sent[-1][0]['x-workspace']==B
     r=await c.post('/api/jobs',headers=h,json={'targets':['http://localhost/'],'authorized':True,'budget_usd':.1,'timeout_minutes':1,'personas':[pb]});assert r.status_code==422,'persona from another workspace'
 print('Passed: applications, environments, personas and runs stay inside their workspace and its scope.')
asyncio.run(main())
