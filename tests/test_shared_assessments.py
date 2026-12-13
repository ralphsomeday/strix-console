"""0.13: assessments belong to their workspace; every operator sees them; archive is personal; stops are recorded."""
import os,sys,pathlib,tempfile,asyncio,json
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
async def main():
 with tempfile.TemporaryDirectory(prefix='strix-shared-') as td, temporary_database() as dsn:
  env={'APP_ENV':'production','WORKER_TOKEN':'w'*40,'WORKER_DATA_DIR':td,'DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.worker import create_app
   from app.common import database
   app=create_app();transport=httpx.ASGITransport(app=app)
   async with httpx.AsyncClient(transport=transport,base_url='http://worker') as c:
    body={'target':'https://staging.example.com','budget_usd':.1,'authorized':True,'mode':'quick','timeout_minutes':1}
    base={'X-Worker-Token':'w'*40,'X-Approved-Target':'staging.example.com','X-LLM-API-Key':'k','X-LLM-Model':'openai/m'}
    def H(op,ws=None):return base|{'X-Operator':op}|({'X-Workspace':ws} if ws else {})
    assert (await c.post('/jobs',json=body,headers=H('one'))).status_code==422,'a new job needs a workspace'
    assert (await c.post('/jobs',json=body,headers=H('one','Bad WS'))).status_code==422
    r=await c.post('/jobs',json=body,headers=H('one','default'));assert r.status_code==202,r.text;j=r.json()['id']
    r=await c.post('/jobs',json=body,headers=H('one','w2'));assert r.status_code==202,r.text;k=r.json()['id']
    d=(await c.get('/jobs/'+j,headers=H('two','w2'))).json()
    assert d['id']==j and d['workspace_id']=='default' and d['started_by']=='one' and d['stopped_by'] is None,'any operator, any tab can open it'
    assert [x['id'] for x in (await c.get('/jobs',headers=H('two','default'))).json()]==[j]
    assert [x['id'] for x in (await c.get('/jobs',headers=H('two','w2'))).json()]==[k]
    assert (await c.get('/jobs',headers=H('two'))).status_code==422,'a list needs a workspace'
    d=(await c.post('/jobs/'+j+'/cancel',headers=H('two','default'))).json();assert d['status']=='cancelled' and d['started_by']=='one' and d['stopped_by']=='two',d
    with database() as db:assert [r['action'] for r in db.execute("SELECT action FROM job_events WHERE job_id=? AND subject='two'",(j,))]==['cancel']
    assert (await c.post('/jobs/'+j+'/archive',headers=H('one','default'))).json()['archived'] is True
    assert (await c.get('/jobs',headers=H('one','default'))).json()==[] and [x['archived'] for x in (await c.get('/jobs',headers=H('two','default'))).json()]==[False],'archive is personal'
    assert (await c.get('/jobs/'+j,headers=H('two','default'))).json()['archived'] is False
    assert (await c.post('/jobs/'+j+'/restore',headers=H('one','default'))).json()['archived'] is False
    with database() as db:db.execute("INSERT INTO job_artifacts VALUES (?,'report',?,0)",(j,b'# Shared report'))
    assert (await c.get('/jobs/'+j+'/report',headers=H('two','w2'))).text=='# Shared report'
    with database() as db:db.execute("UPDATE jobs SET status='running',worker_id='wk1' WHERE id=?",(k,));db.execute("INSERT INTO workers VALUES ('wk1',2,0,9e12)")
    q=(await c.get('/queue',headers=H('two','default'))).json()
    assert [w['jobs'] for w in q['workers']]==[[k]] and q['jobs']==[{'id':k,'workspace_id':'w2','started_by':'one','status':'running','worker_id':'wk1'}],q
    r=await c.post('/jobs/'+k+'/budget',headers=H('two','default'),json={'budget_usd':.2});assert r.status_code==200,r.text
    with database() as db:assert [(e['subject'],e['action'],e['detail']) for e in db.execute("SELECT * FROM job_events WHERE job_id=?",(k,))]==[('two','budget','0.20')]
 print('Passed: assessments are shared within their workspace, archive is personal, and stops and budget raises record who did them.')
asyncio.run(main())
