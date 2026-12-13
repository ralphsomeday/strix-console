import os,sys,pathlib,tempfile,asyncio,json,base64,time
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
from cryptography.fernet import Fernet
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
async def main():
 with tempfile.TemporaryDirectory(prefix='strix-settings-check-') as td, temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal:8080','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.web import create_app
   from app.common import database
   app=create_app()
   with database() as c:
    for i in ['one','two']:c.execute('INSERT INTO sessions VALUES (?,?,?,?)',(i,i,'csrf-'+i,time.time()+900))
   def cookie(i):return TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':i}).encode())).decode()
   real=httpx.AsyncClient
   calls=[]
   async def remote(req):
    calls.append(req)
    if req.url.host=='worker.internal':return httpx.Response(200,json={'ready':False,'fixture':False,'allowed_hosts':['localhost'],'max_budget_usd':1})
    if req.url.host=='api.openai.com' and req.method=='POST':return httpx.Response(429,json={'error':{'code':'credit_balance_exhausted','message':'sensitive-provider-error-'+payload['api_key']}})
    if req.url.host=='api.openai.com':return httpx.Response(200,json={'data':[{'id':'test-chat-model'},{'id':'test-embedding-model'}]})
    if req.url.host=='openrouter.ai':return httpx.Response(200,json={'data':[{'id':'z-ai/test-chat','supported_parameters':['tools']},{'id':'test/no-tools','supported_parameters':[]}]})
    raise AssertionError('Unexpected destination')
   def mock_client(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
   transport=httpx.ASGITransport(app=app)
   async with real(transport=transport,base_url='http://localhost:8787') as c:
    assert (await c.get('/api/settings')).status_code==401
    c.cookies.set('strix_session',cookie('one'))
    payload={'provider':'openai','model':'test-model','api_key':'test-key-only-no-real-provider-credential'}
    assert (await c.put('/api/settings/llm',json=payload)).status_code==403
    headers={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-one'}
    r=await c.put('/api/settings/llm',json=payload,headers=headers);assert r.status_code==200,r.text;assert payload['api_key'] not in r.text
    bad=await c.put('/api/settings/llm',json=payload|{'api_key':'sensitive-test-'+('x'*1100)},headers=headers);assert bad.status_code==422 and 'sensitive-test' not in bad.text
    r=await c.get('/api/settings');assert r.json()['llm']['key_configured'];assert 'api_key' not in r.text and payload['api_key'] not in r.text
    with database() as sql:row=sql.execute('SELECT * FROM llm_profiles WHERE subject=?',('one',)).fetchone();assert row['encrypted_key']!=payload['api_key'];assert payload['api_key'] not in json.dumps(dict(row),default=str)
    import app.web as web
    with patch.object(web.httpx,'AsyncClient',mock_client):
     assert (await c.get('/api/me')).json()['ready']
     assert (await c.post('/api/settings/llm/verify',json=payload|{'api_key':''},headers=headers)).status_code==200
     assert calls[-1].url.host=='api.openai.com' and calls[-1].method=='GET'
     assert calls[-1].headers['Authorization']=='Bearer '+payload['api_key']
     r=await c.post('/api/settings/llm/models',json={'provider':'openai'},headers=headers);assert r.status_code==200 and [x['id'] for x in r.json()['models']]==['test-chat-model']
     r=await c.post('/api/settings/llm/models',json={'provider':'openrouter'},headers=headers);assert r.status_code==200 and [x['id'] for x in r.json()['models']]==['z-ai/test-chat']
     assert calls[-1].method=='GET' and 'Authorization' not in calls[-1].headers
     assert (await c.post('/api/settings/llm/models',json={'provider':'custom'},headers=headers)).status_code==422
     before=len(calls)
     r=await c.post('/api/jobs',headers=headers,json={'target':'http://localhost:9000','mode':'quick','budget_usd':.1,'authorized':True,'timeout_minutes':1})
     assert r.status_code==409 and 'credits' in r.text and payload['api_key'] not in r.text and 'sensitive-provider-error' not in r.text
     assert not any(q.url.host=='worker.internal' and q.method=='POST' for q in calls[before:]),'Quota failure must never queue the worker'
     r=await c.post('/api/settings/llm/preflight',headers=headers,json=payload|{'api_key':''});assert r.status_code==409

    azure=payload|{'provider':'azure','model':'my-deployment','endpoint':'https://example.openai.azure.com','api_version':'2024-10-21','input_cost_per_mtok':2,'output_cost_per_mtok':8}
    assert (await c.put('/api/settings/llm',headers=headers,json=azure|{'endpoint':'http://127.0.0.1'})).status_code==422
    assert (await c.put('/api/settings/llm',headers=headers,json=azure|{'endpoint':'https://example.openai.azure.com.evil.example'})).status_code==422
    assert (await c.put('/api/settings/llm',headers=headers,json=azure)).status_code==200
    cfg=(await c.get('/api/settings')).json()['llm'];assert cfg['endpoint']==azure['endpoint'] and cfg['input_cost_per_mtok']==2 and 'api_key' not in cfg
    assert (await c.put('/api/settings/budget',headers=headers,json={'default_budget':.2,'ceiling_budget':.5})).status_code==200
    assert (await c.get('/api/settings')).json()['budget_settings']['ceiling_budget']==.5
    assert (await c.put('/api/settings/budget',headers=headers,json={'default_budget':.6,'ceiling_budget':.5})).status_code==422
    assert (await c.put('/api/settings/budget',headers=headers,json={'default_budget':.2,'ceiling_budget':2})).status_code==422
    c.cookies.set('strix_session',cookie('two'));assert not (await c.get('/api/settings')).json()['llm']['key_configured']
    assert (await c.get('/api/settings')).json()['budget_settings']['ceiling_budget']==1

    c.cookies.set('strix_session',cookie('one'))
    assert (await c.put('/api/settings/llm',json=payload|{'provider':'custom'},headers=headers)).status_code==422
    assert (await c.put('/api/settings/workspace',json={'name':'My security team'},headers=headers)).status_code==200
    assert (await c.get('/api/settings')).json()['workspace_name']=='My security team'
    assert (await c.delete('/api/settings/llm',headers=headers)).status_code==200
    assert not (await c.get('/api/settings')).json()['llm']['key_configured']
    with database() as sql:
     sql.execute('INSERT INTO session_deadlines VALUES (?,?)',('one',time.time()+3600))
     sql.execute('UPDATE sessions SET expires=? WHERE sid=?',(time.time()+10,'one'))
    assert (await c.get('/api/settings')).status_code==200
    with database() as sql:
     assert sql.execute('SELECT expires FROM sessions WHERE sid=?',('one',)).fetchone()['expires']>time.time()+800
     sql.execute('UPDATE session_deadlines SET expires=? WHERE sid=?',(time.time()-1,'one'))
    assert (await c.get('/api/settings')).status_code==401
   print('Passed: authentication, CSRF, encrypted storage, write-only readback, per-operator isolation, allowlisted metadata-only verification, provider rejection, workspace name, key removal.')
asyncio.run(main())
