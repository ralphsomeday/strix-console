"""0.11: saved Applications with environments; an assessment is a run of an environment."""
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
   with database() as c:
    for i in ['one','two']:c.execute('INSERT INTO sessions VALUES (?,?,?,?)',(i,i,'csrf-'+i,time.time()+900))
   def cookie(i):return TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':i}).encode())).decode()
   real=httpx.AsyncClient;calls=[];n=[0]
   async def remote(req):
    calls.append(req)
    if req.url.host=='worker.internal' and req.method=='POST' and req.url.path=='/jobs':
     n[0]+=1;return httpx.Response(202,json={'id':f'{n[0]:032x}','status':'queued'})
    if req.url.host=='worker.internal' and req.url.path=='/jobs':
     return httpx.Response(200,json=[{'id':f'{1:032x}','status':'queued','target':'http://localhost/'},{'id':'f'*32,'status':'completed','target':'http://localhost/'}])
    if req.url.host=='worker.internal':return httpx.Response(200,json={'ready':False,'fixture':False,'allowed_hosts':['localhost'],'max_budget_usd':1,'max_scan_minutes':240,'max_agent_turns':500})
    return httpx.Response(200,json={})
   def mock(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
   import app.web as web
   async with real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c, real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as other:
    c.cookies.set('strix_session',cookie('one'));other.cookies.set('strix_session',cookie('two'))
    h={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-one'};h2={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-two'}
    assert (await c.post('/api/settings/llm/connections',headers=h,json={'name':'Mine','provider':'openai','model':'m1','api_key':'k'*24})).status_code==200
    assert (await other.post('/api/settings/llm/connections',headers=h2,json={'name':'Theirs','provider':'openai','model':'m2','api_key':'q'*24})).status_code==200
    assert (await c.post('/api/applications',json={'name':'Acme Shop'})).status_code==403,'CSRF required'
    r=await c.post('/api/applications',headers=h,json={'name':'Acme Shop','description':'Customer and admin portal'});assert r.status_code==200,r.text;a=r.json()['id']
    assert (await c.post('/api/applications',headers=h,json={'name':'Acme Shop'})).status_code==409
    cfg={'goal':'full','mode':'quick','budget_usd':.1,'timeout_minutes':1,'max_turns':200,'skills':['vulnerabilities/idor'],'instructions':'Test the buyer flows'}
    r=await c.post(f'/api/applications/{a}/environments',headers=h,json={'name':'Staging','targets':['https://evil.example/'],'run_config':cfg});assert r.status_code==422,r.text
    r=await c.post(f'/api/applications/{a}/environments',headers=h,json={'name':'Staging','targets':['http://localhost/'],'run_config':cfg});assert r.status_code==200,r.text;e=r.json()['id']
    assert (await c.post(f'/api/applications/{a}/environments',headers=h,json={'name':'Staging','targets':['http://localhost/'],'run_config':cfg})).status_code==409
    lst=(await other.get('/api/applications')).json()  # shared across the workspace
    assert [x['name'] for x in lst]==['Acme Shop'] and lst[0]['environments'][0]['name']=='Staging' and lst[0]['environments'][0]['targets']==['http://localhost/'] and lst[0]['environments'][0]['last_run'] is None
    plan=(await c.post('/api/plans',headers=h,json={'name':'Buyer flows','run_config':cfg})).json()['id']
    with patch.object(web.httpx,'AsyncClient',mock):
     r=await c.post(f'/api/environments/{e}/run',headers=h,json={'plan_id':plan});assert r.status_code==202,r.text;job=r.json()['id']
     sent=json.loads([q for q in calls if q.method=='POST' and q.url.path=='/jobs'][-1].content)['scan']
     assert sent['targets']==['http://localhost/'] and sent['instructions']=='Test the buyer flows' and sent['max_turns']==200 and sent['skills']==['vulnerabilities/idor'] and sent['authorized'] is True
     assert [q for q in calls if q.method=='POST' and q.url.path=='/jobs'][-1].headers['x-llm-model']=='openai/m1'
     # another operator runs it with their own default connection, never the saver's key
     assert (await other.post(f'/api/environments/{e}/run',headers=h2)).status_code==202
     assert [q for q in calls if q.method=='POST' and q.url.path=='/jobs'][-1].headers['x-llm-api-key']=='q'*24
     jobs=(await c.get('/api/jobs')).json()
     assert jobs[0]['environment']=={'id':e,'name':'Staging','application_id':a,'application':'Acme Shop','plan':'Buyer flows'} and jobs[1]['environment'] is None,jobs
     lst=(await c.get('/api/applications')).json();assert job in lst[0]['environments'][0]['runs']
     r=await c.put(f'/api/plans/{plan}',headers=h,json={'name':'Buyer flows','run_config':cfg|{'budget_usd':5}})
     assert r.status_code==422,'budget above the installation limit is refused when saving'
    r=await c.put(f'/api/environments/{e}',headers=h,json={'name':'Staging EU','targets':['http://localhost/','http://localhost/api'],'run_config':cfg});assert r.status_code==200 and r.json()['targets']==['http://localhost/','http://localhost/api']
    assert (await c.delete(f'/api/environments/{e}',headers=h)).status_code==200
    with database() as db:assert db.execute('SELECT count(*) AS n FROM job_environments').fetchone()['n']==0
    r=await c.post(f'/api/applications/{a}/environments',headers=h,json={'name':'Prod','targets':['http://localhost/'],'run_config':cfg});e2=r.json()['id']
    assert (await c.delete(f'/api/applications/{a}',headers=h)).status_code==200
    assert (await c.get('/api/applications')).json()==[]
    with database() as db:assert db.execute('SELECT count(*) AS n FROM environments').fetchone()['n']==0
asyncio.run(main())
print('Passed: applications and environments are saved, scoped, shared and run as assessments.')
