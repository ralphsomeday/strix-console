import os,sys,pathlib,tempfile,asyncio
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
BODY={'target':'https://staging.example.com','budget_usd':.1,'authorized':True,'mode':'quick','timeout_minutes':1}
HEADERS={'X-Worker-Token':'w'*40,'X-Workspace':'default','X-Operator':'one','X-Approved-Target':'staging.example.com','X-LLM-API-Key':'k','X-LLM-Model':'openai/m'}
async def run(paused):
 with tempfile.TemporaryDirectory() as td, temporary_database() as dsn:
  env={'APP_ENV':'production','WORKER_TOKEN':'w'*40,'WORKER_DATA_DIR':td,'DATABASE_URL':dsn,'MAX_SCAN_BUDGET_USD':'1'}|({'ASSESSMENTS_PAUSED':'1'} if paused else {})
  with patch.dict(os.environ,env,clear=True):
   from app.worker import create_app
   async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()),base_url='http://worker') as c:
    r=await c.post('/jobs',json=BODY,headers=HEADERS)
    status=(await c.get('/status',headers=HEADERS)).json()
    jobs=(await c.get('/jobs',headers=HEADERS)).json()
    return r,status,jobs
async def main():
 r,status,jobs=await run(True)
 assert r.status_code==503 and r.json()['detail']=='New assessments are paused by the operator',r.text
 assert status['paused'] is True and jobs==[]
 r,status,jobs=await run(False)
 assert r.status_code==202,r.text
 assert status['paused'] is False and len(jobs)==1
 print('Passed: ASSESSMENTS_PAUSED blocks submission before insert; unset allows it.')
asyncio.run(main())
