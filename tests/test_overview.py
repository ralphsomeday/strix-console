"""0.14: the workspace Overview — open findings by severity, this week's new and fixed, accepted risk,
per application its open counts, "not found in last run", and each environment's last run; other workspaces never counted."""
import os,sys,pathlib,asyncio,json,base64,time
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
async def main():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'shop.test','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.common import database
   from app.web import create_app
   app=create_app()
   SUMMARY={}  # the Worker's jobs: it has its own database and answers /jobs/summary
   now=time.time();day=86400
   with database() as c:
    c.execute('INSERT INTO sessions VALUES (?,?,?,?)',('one','one','csrf-one',now+900))
    c.execute("INSERT INTO workspaces (id,name,description,hosts,created) VALUES ('b','Project B','','[]'::jsonb,1)")
    for a,name,ws in (('a1','Shop','default'),('a2','Admin','default'),('a3','Other','b')):
     c.execute("INSERT INTO applications (id,name,created_by,created,updated,workspace_id) VALUES (?,?,'one',0,0,?)",(a,name,ws))
    for e,a,name in (('e1','a1','Staging'),('e2','a1','Production'),('e3','a2','Dev'),('e4','a3','Dev')):
     c.execute("INSERT INTO environments (id,application_id,name,targets,created,updated) VALUES (?,?,?,'[\"https://shop.test/\"]'::jsonb,0,0)",(e,a,name))
    SUMMARY['11111111111111111111111111111111']={'id':'11111111111111111111111111111111','status':'completed','ended':now-day,'cost_usd':0.42}
    SUMMARY['00000000000000000000000000000000']={'id':'00000000000000000000000000000000','status':'failed','ended':now-5*day,'cost_usd':0.1}
    c.execute("INSERT INTO job_environments (job_id,environment_id,started_by,created) VALUES ('00000000000000000000000000000000','e1','one',?),('11111111111111111111111111111111','e1','one',?)",(now-5*day,now-2*day))
    SUMMARY['22222222222222222222222222222222']={'id':'22222222222222222222222222222222','status':'completed','ended':now-9*day,'cost_usd':0.3}
    c.execute("INSERT INTO job_environments (job_id,environment_id,started_by,created) VALUES ('22222222222222222222222222222222','e1','one',?)",(now-10*day,))
    def f(i,ws,app_,envi,sev,status,first,status_at=None,not_found=None):
     c.execute("INSERT INTO findings (id,workspace_id,application_id,environment_id,scope_key,match_key,title,severity,status,first_seen,last_seen,status_at,not_found_job) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",(i,ws,app_,envi,'env:'+str(envi),'k'+i,'T'+i,sev,status,first,first,status_at,not_found))
    f('1','default','a1','e1','critical','open',now-2*day,not_found='j1')
    f('2','default','a1','e1','high','open',now-30*day)
    f('3','default','a1','e2','high','open',now-30*day)
    f('4','default','a2','e3','medium','open',now-day)
    f('5','default','a2','e3','info','open',now-day)
    f('6','default','a1','e1','low','fixed',now-30*day,status_at=now-day)
    f('7','default','a1','e1','low','fixed',now-30*day,status_at=now-20*day)
    f('8','default','a1','e1','medium','accepted',now-30*day)
    f('9','default',None,None,'low','open',now-30*day)
    f('10','b','a3','e4','critical','open',now-day)
    f('11','default','a2','e3','low','false_positive',now-30*day)
    c.execute("INSERT INTO applications (id,name,created_by,created,updated,workspace_id) VALUES ('a4','Young','one',0,0,'default')")
    f('12','default','a4',None,'high','open',now-3*day)
    f('13','b','a3','e4','high','open',now-day)
   with database() as c:
    for fid,job,sev in (('2','22222222222222222222222222222222','high'),('6','22222222222222222222222222222222','low'),('7','22222222222222222222222222222222','low'),('8','22222222222222222222222222222222','medium'),
                        ('1','11111111111111111111111111111111','critical'),('2','11111111111111111111111111111111','high'),('6','11111111111111111111111111111111','low'),
                        ('2','00000000000000000000000000000000','high'),('11','22222222222222222222222222222222','low'),('13','22222222222222222222222222222222','high')):
     c.execute("INSERT INTO finding_occurrences VALUES (?,?,?,'{}'::jsonb,?)",(fid,job,sev,now))
   SPEND={'on':True}
   cookie=TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':'one'}).encode())).decode()
   running={'id':'j9','status':'running','target':'https://shop.test/','created':now,'mode':'quick'}
   async def remote(req):
    if req.url.path=='/jobs':return httpx.Response(200,json=[running,{'id':'11111111111111111111111111111111','status':'completed'}])
    if req.url.path=='/jobs/summary':
     ids=req.url.params['ids'].split(',');assert len(ids)<=200
     if SPEND.get('fail_old') and '22222222222222222222222222222222' in ids and '11111111111111111111111111111111' not in ids:return httpx.Response(503,json={'detail':'busy'})
     return httpx.Response(200,json=[SUMMARY[i] for i in ids if i in SUMMARY])
    if req.url.path=='/findings-artifacts':return httpx.Response(200,json=[])
    if req.url.path=='/jobs/spend':
     assert req.url.params['days']=='30' and req.headers.get('X-Workspace') is None and req.url.params['workspace']
     return httpx.Response(200,json=SPEND['body']) if 'body' in SPEND else httpx.Response(200,json=[{'day':0,'cost_usd':1.5,'input_tokens':10,'output_tokens':2,'runs':2},{'day':3,'cost_usd':0.25,'input_tokens':5,'output_tokens':1,'runs':1}]) if SPEND['on'] else httpx.Response(404,json={'detail':'Not Found'})
    return httpx.Response(200,json={'ready':False,'fixture':False})
   real=httpx.AsyncClient
   def mock(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
   import app.web as web
   with patch.object(web.httpx,'AsyncClient',mock):
    async with real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c:
     c.cookies.set('strix_session',cookie)
     r=await c.get('/api/overview',headers={'X-Workspace':'default'});assert r.status_code==200,r.text;o=r.json()
     assert o['workspace']['id']=='default'
     assert o['open']=={'critical':1,'high':3,'medium':1,'low':1,'info':1},o['open']
     assert o['false_positive']==1,'every status is counted'
     assert [t['id'] for t in o['top']]==['1','12','2','3','4'] and set(o['top'][0])>={'id','title','severity','application','environment','endpoint'},'the highest open findings, most severe first, at most five'
     assert o['new_7d']==4 and o['fixed_7d']==1 and o['accepted']==1,o
     apps={a['name']:a for a in o['applications']}
     assert list(apps)==['Admin','Shop','Young'] and 'Other' not in apps
     assert apps['Shop']['open']=={'critical':1,'high':2,'medium':0,'low':0,'info':0} and apps['Admin']['open']['info']==1 and apps['Shop']['not_found']==1 and apps['Admin']['not_found']==0
     envs={e['name']:e for e in apps['Shop']['environments']}
     assert envs['Staging']['last_run']=={'job_id':'11111111111111111111111111111111','status':'completed','ended':now-day,'cost_usd':0.42},envs['Staging']
     assert envs['Production']['last_run'] is None
     assert [j['id'] for j in o['running']]==['j9']
     z={'critical':0,'high':0,'medium':0,'low':0,'info':0}
     assert o['trend'][-1]|{}=={'at':o['trend'][-1]['at']}|o['open'] and len(o['trend'])==31,'the trend ends at what is open now and starts with the first finding'
     assert o['open_30d_ago']==z|{'high':2,'low':3},o['open_30d_ago']
     assert o['new_30d']==4 and o['fixed_30d']==2,o
     assert apps['Young']['open_30d_ago'] is None,'tracked for 3 days only: no 30-day baseline, never "0 -> 1, worse"'
     assert apps['Shop']['open_30d_ago']==z|{'high':2,'low':2} and apps['Admin']['open_30d_ago']==z,apps['Shop']['open_30d_ago']
     tests=envs['Staging']['tests']
     assert [(t['job_id'][0],t['total']) for t in tests]==[('2',4),('1',3)],'finished tests only, oldest first, with what each found'
     assert tests[0]['found']==z|{'high':1,'low':2,'medium':1},'a false positive and another workspace\'s finding are not counted'
     assert tests[0]['found']==z|{'high':1,'low':2,'medium':1} and tests[1]['ended']==now-day,tests
     assert envs['Production']['tests']==[] and {e['name']:e for e in apps['Admin']['environments']}['Dev']['tests']==[]
     assert o['spend']=={'days':30,'total_usd':1.75,'runs':3,'by_day':[{'day':0,'cost_usd':1.5,'runs':2},{'day':3,'cost_usd':0.25,'runs':1}]},o['spend']
     SPEND['body']=[{'oops':1}]
     o3=(await c.get('/api/overview',headers={'X-Workspace':'default'}));assert o3.status_code==200 and o3.json()['spend'] is None,'an odd spend answer hides spend, never a 500'
     SPEND.pop('body');SPEND['fail_old']=True
     o4=(await c.get('/api/overview',headers={'X-Workspace':'default'})).json();st={e['name']:e for e in {a['name']:a for a in o4['applications']}['Shop']['environments']}['Staging']
     assert st['last_run']['job_id'].startswith('1'),'the newest runs are asked first and on their own: a failing older batch never hides the last run'
     SPEND.pop('fail_old')
     SPEND['on']=False
     o2=(await c.get('/api/overview',headers={'X-Workspace':'default'})).json();assert o2['spend'] is None and o2['open']==o['open'],'an older Worker without spend: the rest still works'
     with database() as db:assert db.execute("SELECT 1 FROM pg_indexes WHERE tablename='finding_occurrences' AND indexdef LIKE ?",('%(job_id)',)).fetchone(),'the per-test counts, read every 15 s, find occurrences by job through an index'
     o=(await c.get('/api/overview',headers={'X-Workspace':'b'})).json()
     assert o['open']=={'critical':1,'high':1,'medium':0,'low':0,'info':0} and [t['id'] for t in o['top']]==['10','13'] and [a['name'] for a in o['applications']]==['Other']
asyncio.run(main())
print('Passed: the overview counts open, new, fixed and accepted findings per workspace, application and environment, with the trend, each test and spend.')
