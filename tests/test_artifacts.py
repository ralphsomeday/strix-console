"""Reports and final logs survive an empty worker disk. Uses the fixture executor only: no scan, no target request."""
import os,sys,pathlib,tempfile,asyncio,shutil,subprocess,time
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
H={'X-Worker-Token':'w'*40,'X-Workspace':'default','X-Operator':'one','X-Approved-Target':'localhost'}
def env(td,dsn):return {'APP_ENV':'test','FIXTURE_EXECUTOR':'1','WORKER_TOKEN':'w'*40,'WORKER_DATA_DIR':td,'DATABASE_URL':dsn,'MAX_SCAN_BUDGET_USD':'1','PATH':os.environ['PATH']}
def body(target):return {'target':target,'budget_usd':.1,'authorized':True,'mode':'quick','timeout_minutes':1}
async def wait(c,j,statuses,seconds=15):
 end=time.time()+seconds
 while time.time()<end:
  d=(await c.get('/jobs/'+j,headers=H)).json()
  if d['status'] in statuses:return d
  await asyncio.sleep(.1)
 raise AssertionError(f'job {j} stuck at {d["status"]}')

async def test_report_survives_empty_disk():
 with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ,env(td,dsn),clear=True):
  from app.worker import create_app
  app=create_app()
  async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
   j=(await c.post('/jobs',json=body('http://localhost/'),headers=H)).json()['id']
   await wait(c,j,{'completed'})
  shutil.rmtree(td);os.mkdir(td)
  app=create_app()
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
   r=await c.get('/jobs/'+j+'/report',headers=H);assert r.status_code==200 and r.text.startswith('INTEGRATION TEST FIXTURE'),(r.status_code,r.text)
   d=(await c.get('/jobs/'+j,headers=H)).json();assert 'Fixture completed' in d['log'],d

async def test_oversized_report():
 with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ,env(td,dsn),clear=True):
  from app.worker import create_app
  app=create_app()
  async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
   j=(await c.post('/jobs',json=body('http://localhost/oversize'),headers=H)).json()['id']
   d=await wait(c,j,{'completed','failed'})
   assert d['status']=='completed' and 'Report exceeded the 2 MB export limit' in (d['detail'] or ''),d
   r=await c.get('/jobs/'+j+'/report',headers=H);assert r.status_code==404,r.text

async def test_cancel_running():
 with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ,env(td,dsn),clear=True):
  from app.worker import create_app
  app=create_app()
  async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
   j=(await c.post('/jobs',json=body('http://localhost/cancel'),headers=H)).json()['id']
   await wait(c,j,{'running'})
   await asyncio.sleep(.5)
   r=await c.post('/jobs/'+j+'/cancel',headers=H);assert r.json()['status']=='cancelled',r.text
   end=time.time()+6
   while subprocess.run(['pgrep','-f','fixture_scan.py http://localhost/cancel'],capture_output=True).returncode==0:
    assert time.time()<end,'fixture process still running 6 s after cancel'
    await asyncio.sleep(.2)
   assert (await c.get('/jobs/'+j,headers=H)).json()['status']=='cancelled'

async def main():
 for name,fn in list(globals().items()):
  if name.startswith('test_'):await fn()
 print('Passed: report and log survive an empty disk, oversized report handled, running job cancelled. Fixture only.')
asyncio.run(main())
