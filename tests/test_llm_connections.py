"""Several saved LLM connections per operator: name, provider, model, sealed key; one default; chosen per assessment."""
import os,sys,pathlib,asyncio,json,base64,time
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
KEY_A='test-key-a-no-real-credential';KEY_B='test-key-b-no-real-credential'
async def main():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.common import database
   from app.migrations import apply,WEB_MIGRATIONS
   with database() as c:  # an installation from before this release: one key in the legacy table
    apply(c,'web',WEB_MIGRATIONS[:1])
    from cryptography.fernet import Fernet;import hashlib
    seal=Fernet(base64.urlsafe_b64encode(hashlib.sha256(env['SETTINGS_ENCRYPTION_KEY'].encode()).digest()))
    c.execute('INSERT INTO llm_connections VALUES (?,?,?,?,?)',('one','openai','openai/legacy-model',seal.encrypt(KEY_A.encode()).decode(),time.time()))
   from app.web import create_app
   app=create_app()
   with database() as c:
    for i in ['one','two']:c.execute('INSERT INTO sessions VALUES (?,?,?,?)',(i,i,'csrf-'+i,time.time()+900))
    assert c.execute('SELECT count(*) AS n FROM llm_connections').fetchone()['n']==1,'legacy row kept'
   def cookie(i):return TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':i}).encode())).decode()
   real=httpx.AsyncClient;calls=[]
   async def remote(req):
    calls.append(req)
    if req.url.host=='worker.internal' and req.method=='POST':return httpx.Response(202,json={'id':'job-1','status':'queued'})
    if req.url.host=='worker.internal':return httpx.Response(200,json={'ready':False,'fixture':False,'allowed_hosts':['localhost'],'max_budget_usd':1,'max_scan_minutes':240,'max_agent_turns':500})
    return httpx.Response(200,json={})
   def mock(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
   import app.web as web
   async with real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c, real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as other:
    c.cookies.set('strix_session',cookie('one'));other.cookies.set('strix_session',cookie('two'))
    h={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-one'};h2={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-two'}
    lst=(await c.get('/api/settings/llm/connections')).json()
    assert len(lst)==1 and lst[0]['is_default'] and lst[0]['model']=='openai/legacy-model' and lst[0]['name']=='Default','legacy key carried over as the default connection'
    a=lst[0]['id']
    r=await c.post('/api/settings/llm/connections',headers=h,json={'name':'OpenRouter deep','provider':'openrouter','model':'z-ai/glm-5.3','api_key':KEY_B})
    assert r.status_code==200,r.text;b=r.json()['id'];assert not r.json()['is_default'] and KEY_B not in r.text
    assert (await c.post('/api/settings/llm/connections',headers=h,json={'name':'No key','provider':'openai','model':'m'})).status_code==422
    r=await c.put(f'/api/settings/llm/connections/{b}',headers=h,json={'name':'OpenRouter GLM','provider':'openrouter','model':'z-ai/glm-5.3'})
    assert r.status_code==200 and r.json()['name']=='OpenRouter GLM','key kept when left blank'
    lst=(await c.get('/api/settings/llm/connections')).json();assert [x['name'] for x in lst]==['Default','OpenRouter GLM'] and 'encrypted_key' not in json.dumps(lst) and KEY_A not in json.dumps(lst)
    # another operator never sees or touches these
    assert (await other.get('/api/settings/llm/connections')).json()==[]
    assert (await other.put(f'/api/settings/llm/connections/{b}',headers=h2,json={'name':'x','provider':'openrouter','model':'m','api_key':'k'*20})).status_code==404
    assert (await other.delete(f'/api/settings/llm/connections/{b}',headers=h2)).status_code==404
    with patch.object(web.httpx,'AsyncClient',mock):
     job={'targets':['http://localhost/'],'budget_usd':.1,'authorized':True,'timeout_minutes':1}
     assert (await c.post('/api/jobs',headers=h,json=job|{'llm_connection_id':b})).status_code==202
     sent=[q for q in calls if q.url.host=='worker.internal' and q.method=='POST'][-1]
     assert sent.headers['x-llm-model']=='openrouter/z-ai/glm-5.3' and sent.headers['x-llm-api-key']==KEY_B
     assert (await c.post('/api/jobs',headers=h,json=job)).status_code==202
     sent=[q for q in calls if q.url.host=='worker.internal' and q.method=='POST'][-1]
     assert sent.headers['x-llm-model']=='openai/legacy-model' and sent.headers['x-llm-api-key']==KEY_A,'no choice means the default'
     assert (await other.post('/api/jobs',headers=h2,json=job|{'llm_connection_id':b})).status_code==404,'cannot use another operator\'s key'
     # model discovery and checks can use a saved connection's key
     assert (await c.post('/api/settings/llm/verify',headers=h,json={'connection_id':b,'provider':'openrouter','model':'z-ai/glm-5.3'})).status_code==200
     assert calls[-1].headers['Authorization']=='Bearer '+KEY_B
    assert (await c.post(f'/api/settings/llm/connections/{b}/default',headers=h)).status_code==200
    lst=(await c.get('/api/settings/llm/connections')).json();assert [x['is_default'] for x in lst]==[False,True]
    assert (await c.get('/api/settings')).json()['llm']['model']=='openrouter/z-ai/glm-5.3','settings show the default'
    assert (await c.delete(f'/api/settings/llm/connections/{b}',headers=h)).status_code==200
    lst=(await c.get('/api/settings/llm/connections')).json();assert len(lst)==1 and lst[0]['is_default'],'the remaining connection becomes default'
    assert (await c.delete(f'/api/settings/llm/connections/{a}',headers=h)).status_code==200
    assert not (await c.get('/api/settings')).json()['llm']['key_configured']
 ui=(R/'frontend/src/main.jsx').read_text()
 assert 'function ConnectionList' in ui and "name=\"llm_connection_id\"" in ui and 'llm_connection_id:' in ui
 assert '<NavLink to="/app/new">' not in ui,'New assessment lives on the Assessments page, not in the sidebar'
 print('Passed: several sealed LLM connections, one default, chosen per assessment, isolated per operator; legacy key migrated.')
asyncio.run(main())
