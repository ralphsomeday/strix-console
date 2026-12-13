"""0.13 amendment: an environment says what is tested, an assessment plan says how; personas belong to an environment."""
import os,sys,pathlib,asyncio,json,base64,time
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
CFG={'goal':'full','mode':'deep','budget_usd':.5,'timeout_minutes':30,'max_turns':300,'skills':[],'instructions':'Go deep'}

def migration():
 from app.common import database
 from app.migrations import apply,WEB_MIGRATIONS,WORKER_MIGRATIONS
 with temporary_database() as dsn, patch.dict(os.environ,{'DATABASE_URL':dsn}):
  with database() as c:apply(c,'worker',WORKER_MIGRATIONS);apply(c,'web',WEB_MIGRATIONS[:6])
  with database() as c:
   c.execute("INSERT INTO applications (id,name,created_by,created,updated) VALUES ('a1','Shop','one',0,0)")
   for e,t in (('e1','["https://dev.shop.test/","https://admin.dev.shop.test/"]'),('e2','["https://stg.shop.test/"]')):
    c.execute("INSERT INTO environments VALUES (?,'a1',?,?::jsonb,?::jsonb,0,0)",(e,'Dev' if e=='e1' else 'Staging',t,json.dumps(CFG)))
   for p,url in (('p1','https://admin.dev.shop.test/login'),('p2','https://stg.shop.test/login'),('p3','https://other.test/')):
    c.execute("INSERT INTO personas (id,name,role,login_url,username,login_method,sealed_secrets,created,updated) VALUES (?,?,'R',?,'u','password','\\x00',0,0)",(p,p,url))
   c.execute("INSERT INTO environment_personas VALUES ('e1','p1'),('e2','p1'),('e2','p2')")
  with database() as c:apply(c,'web',WEB_MIGRATIONS)
  with database() as c:
   plans={r['id']:dict(r) for r in c.execute('SELECT * FROM assessment_plans')}
   assert {p['name'] for p in plans.values()}=={'Shop · Dev','Shop · Staging'} and all(p['workspace_id']=='default' for p in plans.values())
   e1=c.execute("SELECT last_run FROM environments WHERE id='e1'").fetchone()['last_run']
   assert plans[e1['plan_id']]['name']=='Shop · Dev' and plans[e1['plan_id']]['config']['mode']=='deep' and e1['persona_ids']==['p1'],e1
   owner={r['id']:r['environment_id'] for r in c.execute('SELECT id,environment_id FROM personas')}
   assert owner=={'p1':'e1','p2':'e2','p3':None},owner  # p1 signs in on a Dev host, so Dev wins over Staging
   assert c.execute("SELECT count(*) AS n FROM environments").fetchone()['n']==2  # nothing deleted

async def api():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost,admin.localhost,b.localhost','MAX_SCAN_BUDGET_USD':'1'}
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
     sent.append(json.loads(req.content));n[0]+=1;return httpx.Response(202,json={'id':f'{n[0]:032x}','status':'queued'})
    if req.url.host=='worker.internal' and req.url.path=='/jobs':return httpx.Response(200,json=[])
    return httpx.Response(200,json={'ready':False,'fixture':False,'allowed_hosts':['localhost'],'max_budget_usd':1,'max_scan_minutes':240,'max_agent_turns':500})
   def mock(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
   import app.web as web
   with patch.object(web.httpx,'AsyncClient',mock):
    async with real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c:
     c.cookies.set('strix_session',cookie);h={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-one'}
     assert (await c.post('/api/settings/llm/connections',headers=h,json={'name':'Mine','provider':'openai','model':'m1','api_key':'k'*24})).status_code==200
     # plans: per workspace, unique names, installation limits
     assert (await c.post('/api/plans',headers=h,json={'name':'Deep','run_config':CFG|{'budget_usd':5}})).status_code==422
     assert (await c.post('/api/plans',headers=h,json={'name':'Deep','run_config':CFG|{'timeout_minutes':999}})).status_code==422
     r=await c.post('/api/plans',headers=h,json={'name':'Deep','run_config':CFG});assert r.status_code==200,r.text;deep=r.json()['id']
     assert (await c.post('/api/plans',headers=h,json={'name':'Deep','run_config':CFG})).status_code==409
     quick=(await c.post('/api/plans',headers=h,json={'name':'Quick','run_config':CFG|{'mode':'quick','budget_usd':.1}})).json()['id']
     assert [p['name'] for p in (await c.get('/api/plans')).json()]==['Deep','Quick']
     r=await c.put(f'/api/plans/{quick}',headers=h,json={'name':'Quick check','run_config':CFG|{'mode':'quick','budget_usd':.1}});assert r.status_code==200 and r.json()['name']=='Quick check'
     B=(await c.post('/api/workspaces',headers=h,json={'name':'Project B'})).json()['id']
     assert (await c.get('/api/plans',headers={'X-Workspace':B})).json()==[]
     other_plan=(await c.post('/api/plans',headers=h|{'X-Workspace':B},json={'name':'Deep','run_config':CFG})).json()['id']  # same name, other workspace
     # environments are only name + targets
     a=(await c.post('/api/applications',headers=h,json={'name':'Shop'})).json()['id']
     r=await c.post(f'/api/applications/{a}/environments',headers=h,json={'name':'Dev','targets':['http://localhost/','http://admin.localhost/']});assert r.status_code==200,r.text;e=r.json()['id']
     assert 'run_config' not in r.json() and r.json()['last_run'] is None
     e2=(await c.post(f'/api/applications/{a}/environments',headers=h,json={'name':'Staging','targets':['http://b.localhost/']})).json()['id']
     # personas are created inside an environment; the sign-in page is one of its targets plus a path
     P={'name':'customer-a','role':'Customer','avatar':'teal','username':'a@example.test','login_method':'password','password':'Pass-12345'}
     r=await c.post(f'/api/environments/{e}/personas',headers=h,json=P|{'login_target':'http://b.localhost/','login_path':'/login'});assert r.status_code==422,'not a target of this environment'
     r=await c.post(f'/api/environments/{e}/personas',headers=h,json=P|{'login_target':'http://admin.localhost/','login_path':'//evil.test/x'});assert r.status_code==422,'a path cannot change the host'
     r=await c.post(f'/api/environments/{e}/personas',headers=h,json=P|{'login_target':'http://admin.localhost/','login_path':'/login'});assert r.status_code==200,r.text;pa=r.json()
     assert pa['login_url']=='http://admin.localhost/login' and pa['environment']=={'id':e,'name':'Dev','application_id':a,'application':'Shop'},pa
     r=await c.post(f'/api/environments/{e2}/personas',headers=h,json=P|{'login_target':'http://b.localhost/','login_path':'/sign-in'});assert r.status_code==200,'same name in another environment';pb=r.json()['id']
     assert (await c.post(f'/api/environments/{e}/personas',headers=h,json=P|{'login_target':'http://localhost/','login_path':'/'})).status_code==409
     assert {p['id'] for p in (await c.get('/api/personas')).json()}=={pa['id'],pb}
     assert [p['id'] for p in (await c.get(f'/api/personas?environment={e2}')).json()]==[pb]
     r=await c.post(f"/api/personas/{pa['id']}/copy",headers=h,json={'environment_id':e2,'login_target':'http://b.localhost/'});assert r.status_code==409,'customer-a already exists in Staging'
     r=await c.put(f"/api/personas/{pa['id']}",headers=h,json=P|{'name':'customer-b','password':None,'login_target':'http://localhost/','login_path':'/account/login'})
     assert r.status_code==200 and r.json()['login_url']=='http://localhost/account/login',r.text
     r=await c.post(f"/api/personas/{pa['id']}/copy",headers=h,json={'environment_id':e2,'login_target':'http://b.localhost/'});assert r.status_code==200,r.text
     assert r.json()['login_url']=='http://b.localhost/account/login' and r.json()['environment']['id']==e2 and r.json()['secrets_saved']==['password']
     # duplicate in the same environment under a new name (0.13.1); the sealed secret comes along
     r=await c.post(f"/api/personas/{pa['id']}/copy",headers=h,json={'environment_id':e,'login_target':'http://localhost/','name':'customer-b-2'});assert r.status_code==200,r.text
     assert r.json()['name']=='customer-b-2' and r.json()['environment']['id']==e and r.json()['secrets_saved']==['password']
     dup=r.json()['id']
     assert (await c.post(f"/api/personas/{pa['id']}/copy",headers=h,json={'environment_id':e,'login_target':'http://localhost/'})).status_code==409,'same name, same environment'
     assert (await c.post(f"/api/personas/{pa['id']}/copy",headers=h,json={'environment_id':e,'login_target':'http://localhost/','name':'Bad Name'})).status_code==422
     assert (await c.delete(f'/api/personas/{dup}',headers=h)).status_code in (200,204)
     # a run = environment targets + a plan + that environment's personas
     assert (await c.post(f'/api/environments/{e}/run',headers=h,json={})).status_code==422,'no plan chosen yet'
     assert (await c.post(f'/api/environments/{e}/run',headers=h,json={'plan_id':other_plan})).status_code==404,'plan from another workspace'
     assert (await c.post(f'/api/environments/{e}/run',headers=h,json={'plan_id':deep,'targets':['http://b.localhost/']})).status_code==422
     assert (await c.post(f'/api/environments/{e}/run',headers=h,json={'plan_id':deep,'targets':[]})).status_code==422
     assert (await c.post(f'/api/environments/{e}/run',headers=h,json={'plan_id':deep,'persona_ids':[pb]})).status_code==422,'persona of another environment'
     r=await c.post(f'/api/environments/{e}/run',headers=h,json={'plan_id':deep,'targets':['http://admin.localhost/'],'persona_ids':[pa['id']]});assert r.status_code==202,r.text;j1=r.json()['id']
     s=sent[-1]['scan'];assert s['mode']=='deep' and s['instructions']=='Go deep' and s['targets'][0]=='http://admin.localhost/' and 'http://b.localhost/' not in s['targets']
     assert 'http://localhost/' in s['targets'],'the persona sign-in site is added, as before'
     assert [p['name'] for p in sent[-1]['persona_bundle']]==['customer-b']
     envs=(await c.get('/api/applications')).json()[0]['environments'];dev=next(x for x in envs if x['id']==e)
     assert dev['last_run']=={'plan_id':deep,'plan':'Deep','targets':['http://admin.localhost/'],'persona_ids':[pa['id']]} and dev['personas']==[pa['id']],dev
     r=await c.post(f'/api/environments/{e}/run',headers=h,json={});assert r.status_code==202,'run again = last choice'
     assert sent[-1]['scan']['targets'][0]=='http://admin.localhost/' and sent[-1]['scan']['mode']=='deep'
     with database() as db:assert db.execute('SELECT plan_id,plan_name FROM job_environments WHERE job_id=?',(j1,)).fetchone()=={'plan_id':deep,'plan_name':'Deep'}
     assert (await c.delete(f'/api/plans/{deep}',headers=h)).status_code==200
     r=await c.post(f'/api/environments/{e}/run',headers=h,json={});assert r.status_code==422 and 'plan' in r.text,'the remembered plan is gone'
     # 0.13.2: start an environment with a focus chosen on the spot, no saved plan
     r=await c.post(f'/api/environments/{e}/run',headers=h,json={'run_config':{'goal':'roles','mode':'quick','budget_usd':.5,'timeout_minutes':20,'instructions':'Check roles'},'persona_ids':[pa['id']]});assert r.status_code==202,r.text;j2=r.json()['id']
     assert sent[-1]['scan']['mode']=='quick' and sent[-1]['scan']['instructions']=='Check roles' and [p['name'] for p in sent[-1]['persona_bundle']]==['customer-b']
     with database() as db:assert db.execute('SELECT plan_id,plan_name FROM job_environments WHERE job_id=?',(j2,)).fetchone()=={'plan_id':None,'plan_name':'Custom'}
     assert (await c.post(f'/api/environments/{e}/run',headers=h,json={'plan_id':'nope','run_config':{'mode':'quick'}})).status_code==404,'a named plan must exist'
     assert (await c.post(f'/api/environments/{e}/run',headers=h,json={'run_config':{'mode':'reckless'}})).status_code==422
     # deleting an environment keeps its personas, unassigned
     assert (await c.delete(f'/api/environments/{e2}',headers=h)).status_code==200
     assert {p['id']:p['environment'] for p in (await c.get('/api/personas')).json()}[pb] is None
migration()
asyncio.run(api())
print('Passed: plans live apart from environments; runs pick targets, a plan and the environment\'s personas; personas belong to an environment.')
