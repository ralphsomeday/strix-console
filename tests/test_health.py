import os,sys,pathlib,tempfile,asyncio
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
async def main():
 with tempfile.TemporaryDirectory() as td, temporary_database() as dsn:
  with patch.dict(os.environ,{'APP_ENV':'production','WORKER_TOKEN':'w'*40,'WORKER_DATA_DIR':td,'DATABASE_URL':dsn},clear=True):
   from app.worker import create_app
   app=create_app()
   async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
    r=await c.get('/healthz');assert r.status_code==200 and r.json()=={'status':'ok'},r.text
    with patch.dict(os.environ,{'DATABASE_URL':'postgresql://nobody:x@127.0.0.1:1/none?connect_timeout=2'}):
     r=await c.get('/healthz');assert r.status_code==503,r.text
 print('Passed: worker /healthz needs no token and reports database reachability.')
asyncio.run(main())
