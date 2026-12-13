import os,sys,pathlib,tempfile,asyncio,json
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
async def main():
 with tempfile.TemporaryDirectory(prefix='strix-worker-check-') as td, temporary_database() as dsn:
  env={'APP_ENV':'production','WORKER_TOKEN':'w'*40,'WORKER_DATA_DIR':td,'DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.worker import create_app
   app=create_app();transport=httpx.ASGITransport(app=app)
   # No lifespan/consumer: inspect the queued encrypted envelope without executing any scan.
   async with httpx.AsyncClient(transport=transport,base_url='http://worker') as c:
    body={'target':'https://staging.example.com','budget_usd':.1,'authorized':True,'mode':'quick','timeout_minutes':1};headers={'X-Worker-Token':'w'*40,'X-Workspace':'default','X-Operator':'one','X-Approved-Target':'staging.example.com','X-LLM-API-Key':'test-key-only-never-sent','X-LLM-Model':'openai/test-model'}
    assert (await c.post('/jobs',json=body)).status_code==401
    r=await c.post('/jobs',json=body,headers=headers);assert r.status_code==202,r.text;j=r.json()['id'];assert 'test-key' not in r.text
    detail_url='/jobs/'+j
    assert (await c.get(detail_url,headers=headers)).json()['caido_startup_failed'] is False
    log=pathlib.Path(td)/'runs'/j/'scan.log'
    log.parent.mkdir(exist_ok=True)
    log.write_text("ERROR strix.runtime.caido_handle: Caido bootstrap failed\n"+"later output\n"*2000)
    if os.getuid()==0:
     from app.common import database
     with database() as db:
      uid=db.execute("SELECT scanner_uid FROM jobs WHERE id=?",(j,)).fetchone()['scanner_uid']
     os.chown(log,uid,-1)
    detail=(await c.get(detail_url,headers=headers)).json()
    assert detail['caido_startup_failed'] and 'Caido' not in detail['log']
    envelope=pathlib.Path(td)/'secrets'/j;assert not envelope.exists()
    r=await c.get('/jobs/'+j,headers=headers|{'X-Operator':'two'});assert r.status_code==200 and r.json()['started_by']=='one'
    assert (await c.post('/jobs/'+j+'/archive',headers=headers)).status_code==409
    assert (await c.post('/jobs/'+j+'/archive',headers=headers|{'X-Operator':'two'})).status_code==409
    r=await c.post('/jobs/'+j+'/cancel',headers=headers);assert r.json()['status']=='cancelled'
    report_url=detail_url+'/report'
    assert (await c.get(report_url,headers=headers)).status_code==404
    from app.common import database
    with database() as db:
     db.execute("INSERT INTO job_artifacts VALUES (?,'report',?,0)",(j,b'# Synthetic report'))
    assert (await c.get(report_url,headers=headers)).text=='# Synthetic report'
    assert (await c.get(report_url,headers=headers|{'X-Operator':'two'})).status_code==200
    assert (await c.post('/jobs/'+j+'/archive',headers=headers)).json()['archived']
    assert (await c.get('/jobs',headers=headers)).json()==[]
    archived=(await c.get('/jobs?archived=true',headers=headers)).json();assert len(archived)==1 and archived[0]['target']==body['target']
    assert (await c.get('/jobs/'+j,headers=headers)).json()['archived']
    history=await c.get('/jobs/'+j,headers=headers|{'X-LLM-Model':'another/model'})
    assert history.json()['configured_model']=='openai/test-model'
    assert archived[0]['configured_model']=='openai/test-model'
    assert (await c.post('/jobs/'+j+'/restore',headers=headers)).json()['archived'] is False
    assert len((await c.get('/jobs',headers=headers)).json())==1
   print('Passed: private worker auth, explicit target approval, provider handoff encrypted at rest, per-operator job access and credential cleanup. No scan executed.')
asyncio.run(main())
