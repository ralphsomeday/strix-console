"""Stage 3: several scans per Worker, each in its own folder; progress kept in Postgres. Fixture executor only."""
import os,sys,pathlib,tempfile,asyncio,time,json,re
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
from tests.test_artifacts import H,env,body,wait

async def statuses(c,ids):return [(await c.get('/jobs/'+j,headers=H)).json()['status'] for j in ids]

async def three_at_once():
 with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ,env(td,dsn)|{'MAX_CONCURRENT_SCANS':'3','MAX_QUEUED_SCANS':'5'},clear=True):
  from app.worker import create_app
  from app.common import max_concurrent_scans,database
  assert max_concurrent_scans()==3
  app=create_app()
  async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
   ids=[(await c.post('/jobs',json=body('http://localhost/slow'),headers=H)).json()['id'] for _ in range(3)]
   end=time.time()+10;seen=[]
   while time.time()<end:
    seen=await statuses(c,ids)
    if seen==['running']*3:break
    assert 'completed' not in seen,('one finished before all three ran',seen)
    await asyncio.sleep(.1)
   assert seen==['running']*3,seen
   folders={j:pathlib.Path(td)/'runs'/j for j in ids}
   assert all(f.is_dir() for f in folders.values()) and len(set(folders.values()))==3
   # progress comes from Postgres: written by the owning Worker every few seconds, readable without the folder
   end=time.time()+8
   while time.time()<end:
    with database() as db:n=db.execute("SELECT count(*) AS n FROM job_progress WHERE job_id = ANY(?)",(ids,)).fetchone()['n']
    if n==3:break
    await asyncio.sleep(.2)
   assert n==3,n
   for j in ids:await wait(c,j,{'completed'},20)
   import shutil;shutil.rmtree(folders[ids[0]])
   p=(await c.get('/jobs/'+ids[0]+'/progress',headers=H)).json()
   assert p['live'] is False and p['phase']=='completed' and p['agents'],p
   d=(await c.get('/jobs/'+ids[0],headers=H)).json();assert 'Fixture completed' in d['log']

async def one_at_a_time():
 with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ,env(td,dsn)|{'MAX_CONCURRENT_SCANS':'1'},clear=True):
  from app.worker import create_app
  from app.common import max_concurrent_scans
  assert max_concurrent_scans()==1
  with patch.dict(os.environ,{'MAX_CONCURRENT_SCANS':'99'}):assert max_concurrent_scans()==8
  with patch.dict(os.environ,{'MAX_CONCURRENT_SCANS':'0'}):assert max_concurrent_scans()==1
  app=create_app()
  async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
   a=(await c.post('/jobs',json=body('http://localhost/slow'),headers=H)).json()['id']
   b=(await c.post('/jobs',json=body('http://localhost/slow'),headers=H)).json()['id']
   await wait(c,a,{'running'})
   await asyncio.sleep(.6)
   assert await statuses(c,[a,b])==['running','queued']
   await wait(c,b,{'completed'},20)

asyncio.run(three_at_once());asyncio.run(one_at_a_time())
src=(R/'app/worker.py').read_text()
body_src=src[src.index('    async def execute('):src.index('    REPORT_LIMIT')]
assert 'rmtree(Path("/workspace")' not in body_src and 'shutil.rmtree(workspace, ignore_errors=False) if workspace.exists() else None' not in body_src
assert 'isolate(' in body_src and 'STRIX_CAIDO_PORT' in body_src
print('Passed: three scans at once in separate folders, a one-slot Worker queues the second, progress served from Postgres.')
