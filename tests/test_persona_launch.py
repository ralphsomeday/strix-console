"""0.11: an assessment carries its personas — sealed on the Worker, never in the scan record or the brief."""
import os,sys,pathlib,asyncio,json,base64,time,hashlib,tempfile
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
from tests.test_artifacts import H,env as worker_env,body
PW='Buyer-Pass-12345';TOTP='JBSWY3DPEHPK3PXP';PW2='Broker-Pass-6789'

# 1. The brief tells the agents who they can be and how to get each secret, without any secret in it.
from app.persona_brief import persona_brief
bundle=[{'name':'buyer-a','role':'Buyer','description':'One saved search','login_url':'http://localhost/login','username':'buyer@example.test','login_method':'password_totp','password':PW,'totp_secret':TOTP},
        {'name':'broker-b','role':'Broker','description':'','login_url':'http://localhost/login','username':'broker@example.test','login_method':'password','password':PW2}]
brief=persona_brief(bundle)
assert 'buyer-a' in brief and 'broker-b' in brief and 'persona password buyer-a' in brief and 'persona code buyer-a' in brief and 'persona code broker-b' not in brief
assert PW not in brief and TOTP not in brief and PW2 not in brief
assert 'cross' in brief.lower() and 'another' in brief.lower()

async def console():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost,api.localhost','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.common import database
   from app.web import create_app
   import app.web as web
   app=create_app()
   with database() as c:c.execute('INSERT INTO sessions VALUES (?,?,?,?)',('one','one','csrf-one',time.time()+900))
   cookie=TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':'one'}).encode())).decode()
   real=httpx.AsyncClient;calls=[]
   async def remote(req):
    calls.append(req)
    if req.url.host=='worker.internal' and req.method=='POST':return httpx.Response(202,json={'id':'a'*32,'status':'queued'})
    if req.url.host=='worker.internal' and req.url.path=='/jobs':return httpx.Response(200,json=[{'id':'a'*32,'status':'queued'}])
    if req.url.host=='worker.internal' and req.url.path=='/jobs/'+'a'*32:return httpx.Response(200,json={'id':'a'*32,'status':'queued'})
    return httpx.Response(200,json={})
   def mock(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
   async with real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c:
    c.cookies.set('strix_session',cookie);h={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-one'}
    assert (await c.post('/api/settings/llm/connections',headers=h,json={'name':'Mine','provider':'openai','model':'m1','api_key':'k'*24})).status_code==200
    ids=[]
    for p in bundle:
     r=await c.post('/api/personas',headers=h,json={k:v for k,v in p.items()}|{'login_url':'http://api.localhost/login' if p['name']=='broker-b' else p['login_url']});assert r.status_code==200,r.text;ids.append(r.json()['id'])
    job={'targets':['http://localhost/'],'budget_usd':.1,'authorized':True,'timeout_minutes':1,'skills':['vulnerabilities/xss'],'personas':ids}
    with patch.object(web.httpx,'AsyncClient',mock):
     r=await c.post('/api/jobs',headers=h,json=job);assert r.status_code==202,r.text
     sent=json.loads([q for q in calls if q.method=='POST' and q.url.path=='/jobs'][-1].content)
     assert sent['scan']['personas']==ids and PW not in json.dumps(sent['scan']),'the scan record holds ids only'
     assert sent['scan']['targets']==['http://localhost/','http://api.localhost/'],'login hosts join the targets'
     assert {'vulnerabilities/xss','vulnerabilities/idor','vulnerabilities/broken_function_level_authorization','vulnerabilities/business_logic'}<=set(sent['scan']['skills'])
     by={b['name']:b for b in sent['persona_bundle']}
     assert by['buyer-a']['password']==PW and by['buyer-a']['totp_secret']==TOTP and by['broker-b']['password']==PW2 and 'totp_secret' not in by['broker-b']
     with database() as db:assert sorted(r['name'] for r in db.execute('SELECT name FROM job_personas'))==['broker-b','buyer-a']
     lst=(await c.get('/api/jobs')).json();assert [p['name'] for p in lst[0]['personas']]==['broker-b','buyer-a'] and lst[0]['personas'][0]['avatar']=='teal',lst
     d=(await c.get('/api/jobs/'+'a'*32)).json();assert {p['name']:p['role'] for p in d['personas']}=={'buyer-a':'Buyer','broker-b':'Broker'} and d['environment'] is None,d
     assert (await c.post('/api/jobs',headers=h,json=job|{'personas':['nope']})).status_code==404
     with database() as db:db.execute("UPDATE workspaces SET hosts='[\"localhost\"]'::jsonb WHERE id='default'")
     r=await c.post('/api/jobs',headers=h,json=job);assert r.status_code==422 and "broker-b's login URL is outside" in r.text,r.text
     # a saved environment runs with its personas
     a=(await c.post('/api/applications',headers=h,json={'name':'Acme Shop'})).json()['id']
     e=(await c.post(f'/api/applications/{a}/environments',headers=h,json={'name':'Staging','targets':['http://localhost/']})).json()['id']
     with database() as db:db.execute('UPDATE personas SET environment_id=? WHERE id=?',(e,ids[0]))
     plan=(await c.post('/api/plans',headers=h,json={'name':'Quick','run_config':{'mode':'quick','budget_usd':.1,'timeout_minutes':1}})).json()['id']
     assert (await c.post(f'/api/environments/{e}/run',headers=h,json={'plan_id':plan,'persona_ids':[ids[0]]})).status_code==202
     sent=json.loads([q for q in calls if q.method=='POST' and q.url.path=='/jobs'][-1].content)
     assert [b['name'] for b in sent['persona_bundle']]==['buyer-a']
asyncio.run(console())

async def worker():
 with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ,worker_env(td,dsn),clear=True):
  from app.worker import create_app
  from app.common import database
  from cryptography.fernet import Fernet
  app=create_app()
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
   r=await c.post('/jobs',json={'scan':body('http://localhost/'),'persona_bundle':bundle},headers=H);assert r.status_code==202,r.text;j=r.json()['id']
   assert (await c.post('/jobs',json=body('http://localhost/'),headers=H)).status_code==202,'a bare scan body still works'
   assert (await c.post('/jobs',json={'scan':body('http://localhost/'),'persona_bundle':[{'name':'x'}]},headers=H)).status_code==422
   with database() as db:
    scan=db.execute('SELECT scan FROM jobs WHERE id=?',(j,)).fetchone()['scan'];sealed=bytes(db.execute('SELECT sealed FROM job_credentials WHERE job_id=?',(j,)).fetchone()['sealed'])
   assert PW not in scan and PW.encode() not in sealed
   creds=json.loads(Fernet(base64.urlsafe_b64encode(hashlib.sha256(('w'*40).encode()).digest())).decrypt(sealed))
   assert [p['name'] for p in creds['personas']]==['buyer-a','broker-b'] and creds['personas'][0]['password']==PW
asyncio.run(worker())
print('Passed: personas travel sealed to the Worker, join targets and skills, and never enter the scan record or brief.')
