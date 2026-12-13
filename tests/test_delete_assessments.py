"""0.14.5: archived, finished assessments can be deleted for good. The Worker removes the job, its artifacts, progress,
credentials, archive marks and run folder, and keeps an audit event; the Console forgets its environment and persona
links, and tracked findings keep their history with the occurrence shown as deleted."""
import os,sys,pathlib,tempfile,asyncio,json,base64,time
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
H={'X-Worker-Token':'w'*40,'X-Operator':'one'}
J=lambda i:f'{i:032x}'
async def worker_side():
 with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ,{'APP_ENV':'test','WORKER_TOKEN':'w'*40,'WORKER_DATA_DIR':td,'DATABASE_URL':dsn,'MAX_SCAN_BUDGET_USD':'1','PATH':os.environ['PATH']},clear=True):
  from app.worker import create_app
  from app.common import database
  app=create_app()
  async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
   with database() as db:
    for i,status in ((1,'completed'),(2,'completed'),(3,'running'),(4,'failed')):
     db.execute("INSERT INTO jobs (id,owner,scan,status,created,ended,scanner_uid,workspace_id) VALUES (?,'one','{}',?,1,2,?,'default')",(J(i),status,30000+i))
     db.execute("INSERT INTO job_artifacts VALUES (?,'report',?,1)",(J(i),b'# r'))
     db.execute("INSERT INTO job_progress (job_id,snapshot,updated) VALUES (?,'{}'::jsonb,1)",(J(i),))
    for i in (1,3,4):db.execute("INSERT INTO job_archives VALUES (?,'one',1)",(J(i),))
   (pathlib.Path(td)/'runs'/J(1)).mkdir(parents=True);(pathlib.Path(td)/'runs'/J(1)/'scan.log').write_text('x')
   assert (await c.delete('/jobs/'+J(1))).status_code==401,'Worker token required'
   r=await c.delete('/jobs/'+J(2),headers=H);assert r.status_code==409 and 'Archive' in r.text,r.text
   r=await c.delete('/jobs/'+J(3),headers=H);assert r.status_code==409,'a running assessment is never deleted'
   r=await c.delete('/jobs/'+J(1),headers=H);assert r.status_code==200 and r.json()=={'deleted':J(1)},r.text
   with database() as db:
    for t in ('jobs','job_artifacts','job_progress','job_archives'):
     col='id' if t=='jobs' else 'job_id'
     assert db.execute(f"SELECT count(*) AS n FROM {t} WHERE {col}=?",(J(1),)).fetchone()['n']==0,t
    assert db.execute("SELECT count(*) AS n FROM jobs").fetchone()['n']==3,'other assessments untouched'
    ev=db.execute("SELECT subject,action FROM job_events WHERE job_id=?",(J(1),)).fetchall()
    assert [(e['subject'],e['action']) for e in ev]==[('one','delete')],'the deletion is recorded'
   assert not (pathlib.Path(td)/'runs'/J(1)).exists(),'run folder removed'
   assert (await c.get('/jobs/'+J(1),headers=H)).status_code==404
   assert (await c.delete('/jobs/'+J(1),headers=H)).status_code==404
   assert (await c.delete('/jobs/not-an-id',headers=H)).status_code in (404,422)
async def console_side():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost,admin.localhost,b.localhost','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.common import database
   from app.web import create_app
   app=create_app()
   with database() as c:
    c.execute('INSERT INTO sessions VALUES (?,?,?,?)',('one','one','csrf-one',time.time()+900))
    c.execute("INSERT INTO applications (id,name,created_by,created,updated,workspace_id) VALUES ('a1','Shop','one',0,0,'default')")
    c.execute("INSERT INTO environments (id,application_id,name,targets,created,updated) VALUES ('e1','a1','Dev','[\"http://localhost/\"]'::jsonb,0,0)")
    c.execute("INSERT INTO job_environments (job_id,environment_id,started_by,created) VALUES (?,'e1','one',1)",(J(1),))
    c.execute("INSERT INTO job_personas VALUES (?,'p1','customer')",(J(1),))
    c.execute("INSERT INTO findings (id,workspace_id,scope_key,match_key,title,severity,status,first_seen,last_seen,first_job,last_job) VALUES ('f1','default','env:e1','k','SSRF','medium','open',0,0,?,?)",(J(1),J(1)))
    c.execute("INSERT INTO finding_occurrences (finding_id,job_id,severity,seen) VALUES ('f1',?,'medium',1)",(J(1),))
   cookie=TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':'one'}).encode())).decode()
   real=httpx.AsyncClient;calls=[];worker_says=[200]
   async def remote(req):
    if req.url.host=='worker.internal' and req.method=='DELETE':
     calls.append(req.url.path)
     return httpx.Response(worker_says[0],json={'deleted':req.url.path.rsplit('/',1)[-1]} if worker_says[0]==200 else {'detail':'Archive the assessment before deleting it'})
    if req.url.path=='/findings-artifacts':return httpx.Response(200,json=[])
    return httpx.Response(200,json=[])
   def mock(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
   import app.web as web
   with patch.object(web.httpx,'AsyncClient',mock):
    async with real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c:
     c.cookies.set('strix_session',cookie);h={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-one'}
     r=(await c.get('/api/findings',params={'job':J(1),'status':''})).json();assert [x['id'] for x in r]==['f1'],r
     assert (await c.get('/api/findings',params={'job':J(2)})).json()==[],'only findings seen in that assessment'
     assert (await c.delete('/api/jobs/'+J(1),headers={'Origin':'http://localhost:8787'})).status_code==403,'CSRF required'
     worker_says[0]=409
     r=await c.delete('/api/jobs/'+J(1),headers=h);assert r.status_code==409 and 'Archive' in r.text,r.text
     with database() as d:assert d.execute("SELECT count(*) AS n FROM job_environments").fetchone()['n']==1,'nothing forgotten when the Worker refuses'
     worker_says[0]=200
     r=await c.delete('/api/jobs/'+J(1),headers=h);assert r.status_code==200 and r.json()=={'deleted':J(1)},r.text
     assert calls[-1]=='/jobs/'+J(1)
     with database() as d:
      assert d.execute("SELECT count(*) AS n FROM job_environments").fetchone()['n']==0
      assert d.execute("SELECT count(*) AS n FROM job_personas").fetchone()['n']==0
      assert d.execute("SELECT count(*) AS n FROM finding_occurrences").fetchone()['n']==1,'findings keep their history'
     f=(await c.get('/api/findings/f1')).json()
     assert f['occurrences'][0]['deleted'] is True and f['first_job_deleted'] is True,f
asyncio.run(worker_side());asyncio.run(console_side())
src=(R/'frontend/src/main.jsx').read_text()
assert "Delete selected" in src and "method:'DELETE'" in src and 'cannot be undone' in src,'archived list offers a confirmed delete'
assert 'function JobFindings' in src and '<JobFindings ' in src and "'/api/findings?job='" in src,'each assessment lists its findings'
assert 'Assessment deleted' in src,'finding detail shows a deleted assessment without a dead link'
print('Passed: archived, finished assessments delete for good on both services; findings keep their history.')
