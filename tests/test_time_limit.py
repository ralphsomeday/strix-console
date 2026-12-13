"""The scan time limit is an operator setting (MAX_SCAN_MINUTES, default 240), enforced by Worker and Console alike."""
import os,sys,pathlib,tempfile,asyncio
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
from tests.test_artifacts import H,env,body
def job(minutes):return dict(body('http://localhost/'),timeout_minutes=minutes)
async def main():
 from app.common import ScanInput,enforce_scope
 from fastapi import HTTPException
 with tempfile.TemporaryDirectory() as td, temporary_database() as dsn:
  for extra,ok,refused in [({},240,241),({'MAX_SCAN_MINUTES':'30'},30,31)]:
   with patch.dict(os.environ,env(td,dsn)|extra,clear=True):
    from app.worker import create_app
    app=create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
     assert (await c.get('/status',headers=H)).json()['max_scan_minutes']==ok
     r=await c.post('/jobs',json=job(ok),headers=H);assert r.status_code==202,(extra,r.status_code,r.text)
     r=await c.post('/jobs',json=job(refused),headers=H);assert r.status_code==422 and f'{ok} minutes' in r.text,(extra,r.status_code,r.text)
     # the Console calls the same check with its workspace hosts
     try: enforce_scope(ScanInput(**job(refused)),hosts=['localhost']);raise AssertionError('Console check accepted it')
     except HTTPException as e: assert e.status_code==422
  with patch.dict(os.environ,{'MAX_SCAN_MINUTES':'5000'}):
   try: ScanInput(**job(1441));raise AssertionError('accepted more than 24 hours')
   except ValueError: pass
 print('Passed: time limit follows MAX_SCAN_MINUTES (default 240), never above 24 hours.')
asyncio.run(main())
