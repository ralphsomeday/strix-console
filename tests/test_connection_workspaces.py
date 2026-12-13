"""0.14.9: a model connection is available in all workspaces or only in the ones its owner picks. Lists say where it's
available; a run or the copilot in a workspace only uses a connection available there, falling back to one that is."""
import os,sys,pathlib,asyncio,json,base64,time
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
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
     B=(await c.post('/api/workspaces',headers=h,json={'name':'Project B'})).json()['id']
     assert (await c.put(f'/api/workspaces/{B}',headers=h,json={'name':'Project B','description':'','allowed_hosts':['localhost']})).status_code==200
     hb=h|{'X-Workspace':B};conn='/api/settings/llm/connections'
     r=await c.post(conn,headers=h,json={'name':'Everywhere','provider':'openai','model':'m1','api_key':'a'*24});assert r.status_code==200,r.text;every=r.json()
     assert every['workspaces'] is None,'new connections are available in every workspace'
     for bad in ([],['nope']):
      r=await c.post(conn,headers=h,json={'name':'Bad','provider':'openai','model':'m2','api_key':'b'*24,'available_in':'selected','workspaces':bad});assert r.status_code==422,(bad,r.text)
     r=await c.post(conn,headers=h,json={'name':'Only B','provider':'openai','model':'m2','api_key':'b'*24,'available_in':'selected','workspaces':[B,B]});assert r.status_code==200,r.text;only=r.json()
     assert only['workspaces']==[B]
     here={x['name']:x['available_here'] for x in (await c.get(conn)).json()};assert here=={'Everywhere':True,'Only B':False},here
     assert all(x['available_here'] for x in (await c.get(conn,headers={'X-Workspace':B})).json())
     r=await c.put(conn+'/'+only['id'],headers=h,json={'name':'Only B (renamed)','provider':'openai','model':'m2'});assert r.status_code==200 and r.json()['workspaces']==[B],'an edit without available_in keeps the scope'
     assert (await c.post(conn+'/'+only['id']+'/default',headers=h)).status_code==200
     assert (await c.get('/api/settings')).json()['llm']['name']=='Everywhere','the default is skipped where it is not available'
     job={'targets':['http://localhost/'],'authorized':True,'budget_usd':.1,'timeout_minutes':1}
     r=await c.post('/api/jobs',headers=h,json=job);assert r.status_code==202,r.text;assert sent[-1][0]['x-llm-api-key']=='a'*24,'falls back to a connection available here'
     r=await c.post('/api/jobs',headers=h,json=job|{'llm_connection_id':only['id']});assert r.status_code==422 and 'not available in this workspace' in r.text,r.text
     r=await c.post('/api/jobs',headers=hb,json=job);assert r.status_code==202,r.text;assert sent[-1][0]['x-llm-api-key']=='b'*24,'the default where it is available'
     r=await c.put(conn+'/'+only['id'],headers=h,json={'name':'Only B (renamed)','provider':'openai','model':'m2','available_in':'all'});assert r.json()['workspaces'] is None
     assert all(x['available_here'] for x in (await c.get(conn)).json())
 print('Passed: model connections are available in all or chosen workspaces, and runs only use one available in their workspace.')
asyncio.run(main())
