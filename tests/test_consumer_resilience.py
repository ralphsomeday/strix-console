"""A database outage must not stop the job queue for good, and /healthz must report a dead consumer. Fixture executor only."""
import os,sys,pathlib,tempfile,asyncio
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
from tests.test_artifacts import H,env,body,wait
BAD='postgresql://nobody:x@127.0.0.1:1/none?connect_timeout=1'
async def main():
 with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ,env(td,dsn),clear=True):
  from app.worker import create_app
  app=create_app()
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
   r=await c.get('/healthz');assert r.status_code==503,('consumer not started must be unhealthy',r.status_code,r.text)
  async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
   assert (await c.get('/healthz')).status_code==200
   os.environ['DATABASE_URL']=BAD;await asyncio.sleep(1.5);os.environ['DATABASE_URL']=dsn
   j=(await c.post('/jobs',json=body('http://localhost/'),headers=H)).json()['id']
   await wait(c,j,{'completed'})
   assert (await c.get('/healthz')).status_code==200
 print('Passed: queue survives a database outage; /healthz reports a stopped consumer.')
asyncio.run(main())
