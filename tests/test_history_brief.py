"""0.14.4: a run of an environment tells the agent what earlier assessments of that environment found and what the team
decided (fixed with how, accepted risk, false positive, still open), so retests verify fixes instead of rediscovering
known issues. Bounded, newest decisions first, per environment and workspace; a plan can turn it off."""
import os,sys,pathlib,asyncio,json,base64,time
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
CFG={'goal':'full','mode':'standard','budget_usd':.5,'timeout_minutes':30,'max_turns':300,'skills':[],'instructions':'Go deep'}
def add(c,fid,env,status,sev,title,note='',ws='default',endpoint=None,at=0):
 c.execute("INSERT INTO findings (id,workspace_id,scope_key,match_key,title,severity,endpoint,method,status,status_note,status_at,first_seen,last_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,0,0)",
  (fid,ws,'env:'+env,'k:'+fid,title,sev,endpoint,'GET' if endpoint else None,status,note,at))
async def main():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost,admin.localhost,b.localhost','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.common import database
   from app.web import create_app
   from app.findings import history_brief
   app=create_app()
   with database() as c:c.execute('INSERT INTO sessions VALUES (?,?,?,?)',('one','one','csrf-one',time.time()+900))
   cookie=TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':'one'}).encode())).decode()
   real=httpx.AsyncClient;sent=[];n=[0]
   async def remote(req):
    if req.url.host=='worker.internal' and req.method=='POST' and req.url.path=='/jobs':
     sent.append(json.loads(req.content));n[0]+=1;return httpx.Response(202,json={'id':f'{n[0]:032x}','status':'queued'})
    if req.url.path in ('/jobs','/findings-artifacts'):return httpx.Response(200,json=[])
    return httpx.Response(200,json={'ready':False,'fixture':False,'allowed_hosts':['localhost'],'max_budget_usd':1,'max_scan_minutes':240,'max_agent_turns':500})
   def mock(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
   import app.web as web
   with patch.object(web.httpx,'AsyncClient',mock):
    async with real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c:
     c.cookies.set('strix_session',cookie);h={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-one'}
     assert (await c.post('/api/settings/llm/connections',headers=h,json={'name':'Mine','provider':'openai','model':'m1','api_key':'k'*24})).status_code==200
     plan=(await c.post('/api/plans',headers=h,json={'name':'Std','run_config':CFG})).json()['id']
     quiet=(await c.post('/api/plans',headers=h,json={'name':'Fresh eyes','run_config':CFG|{'use_history':False}})).json()['id']
     a=(await c.post('/api/applications',headers=h,json={'name':'Shop'})).json()['id']
     e=(await c.post(f'/api/applications/{a}/environments',headers=h,json={'name':'Dev','targets':['http://localhost/']})).json()['id']
     e2=(await c.post(f'/api/applications/{a}/environments',headers=h,json={'name':'Staging','targets':['http://localhost/']})).json()['id']
     with database() as d:
      d.execute("INSERT INTO workspaces (id,name,description,hosts,created) VALUES ('b','Project B','','[]'::jsonb,1)")
      assert history_brief(d,'default',e)=='','nothing known yet: no brief'
      add(d,'f1',e,'fixed','high','IDOR on orders','Patched in 1.2 (PR #42): ownership check',endpoint='/api/orders/{id}',at=5)
      add(d,'f2',e,'accepted','medium','Verbose server header','Internal tool, accepted by security',at=4)
      add(d,'f3',e,'false_positive','low','Open redirect on /go','Only allows our own domains',at=3)
      add(d,'f4',e,'open','critical','SQL injection in search')
      add(d,'f5',e2,'fixed','high','Staging only issue','x')
      add(d,'f6',e,'fixed','high','Other workspace issue','x',ws='b')
      b=history_brief(d,'default',e)
     for s in ('IDOR on orders','GET /api/orders/{id}','Patched in 1.2 (PR #42)','verify','Verbose server header','Internal tool','Open redirect on /go','false positive','SQL injection in search'):assert s in b,(s,b)
     assert 'Staging only issue' not in b and 'Other workspace issue' not in b,'only this environment, this workspace'
     assert b.index('SQL injection')<b.index('IDOR on orders')<b.index('Verbose server header'),'open first, then fixed, then accepted and false positives'
     with database() as d:
      for i in range(200):add(d,f'g{i}',e,'fixed','low','Filler finding number %d'%i,'n'*300,at=1)
      b=history_brief(d,'default',e)
     assert len(b)<=3000 and 'more not listed' in b and 'SQL injection' in b,'bounded, and the most important stay'
     r=await c.post(f'/api/environments/{e}/run',headers=h,json={'plan_id':plan});assert r.status_code==202,r.text
     ins=sent[-1]['scan']['instructions'];assert ins.startswith('Go deep') and 'IDOR on orders' in ins and len(ins)<=8000,ins[:200]
     r=await c.post(f'/api/environments/{e}/run',headers=h,json={'plan_id':quiet});assert r.status_code==202,r.text
     assert sent[-1]['scan']['instructions']=='Go deep','the plan turned it off'
     long=(await c.post('/api/plans',headers=h,json={'name':'Long','run_config':CFG|{'instructions':'L'*7900}})).json()['id']
     r=await c.post(f'/api/environments/{e}/run',headers=h,json={'plan_id':long});assert r.status_code==202,r.text
     assert len(sent[-1]['scan']['instructions'])<=8000 and sent[-1]['scan']['instructions'].startswith('L'*7900),'the plan\'s own instructions are never cut'
asyncio.run(main())
print('Passed: runs brief the agent on fixed, accepted, false-positive and open findings for that environment, bounded and optional.')
