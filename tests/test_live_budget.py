"""Stage 3: raise a running scan's budget, and the Queue page's Workers view. Fixture executor only."""
import os,sys,pathlib,tempfile,asyncio,io,threading,time
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R));sys.path.insert(0,str(R/'runtime'))
from tests.pg import temporary_database
from tests.test_artifacts import H,env,body,wait

# 1. The runtime wrapper turns a line on stdin into coordinator.resume_budget(max_budget_usd=...).
import budget_control
class Coordinator:
 def __init__(s):s.limits=[]
 async def resume_budget(s,*,max_budget_usd=None):s.limits.append(max_budget_usd);return []
class FakeCli:
 async def run_strix_scan(**kw):
  kw['started'].set()
  for _ in range(100):
   if kw['coordinator'].limits:break
   await asyncio.sleep(.02)
  return kw['budget_policy'] if 'budget_policy' in kw else 'stop'
async def wrapper():
 r,w=os.pipe();stream=os.fdopen(r,'r');out=os.fdopen(w,'w')
 budget_control.install(FakeCli,stream=stream)
 c=Coordinator();started=asyncio.Event()
 task=asyncio.create_task(FakeCli.run_strix_scan(coordinator=c,started=started))
 await started.wait()
 out.write('not json\n{"max_budget_usd": -1}\n{"max_budget_usd": 0.9}\n');out.flush()
 policy=await task
 assert c.limits==[0.9],c.limits
 assert policy=='stop'  # the scan still ends with its report at the limit
asyncio.run(wrapper())

async def api():
 with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ,env(td,dsn)|{'MAX_TOTAL_RUNNING_BUDGET':'0.6','MAX_CONCURRENT_SCANS':'2'},clear=True):
  from app.worker import create_app
  app=create_app()
  async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
   j=(await c.post('/jobs',json=body('http://localhost/budget'),headers=H)).json()['id']
   await wait(c,j,{'running'})
   q=(await c.get('/queue',headers=H)).json()
   assert q['running']==1 and q['max_concurrent']==2 and abs(q['budget_in_use']-.1)<1e-9 and q['budget_cap']==.6,q
   assert len(q['workers'])==1 and q['workers'][0]['slots']==2 and q['workers'][0]['jobs']==[j],q
   other={**H,'X-Operator':'two'}
   assert (await c.get('/queue',headers=other)).json()['workers'][0]['jobs']==[j]  # the Queue is shared, like assessments
   r=await c.post(f'/jobs/{j}/budget',json={'budget_usd':.05},headers=H);assert r.status_code==409,r.text
   r=await c.post(f'/jobs/{j}/budget',json={'budget_usd':5},headers=H);assert r.status_code==422,r.text
   r=await c.post(f'/jobs/{j}/budget',json={'budget_usd':.7},headers=H);assert r.status_code==422 and 'combined' in r.text,r.text
   r=await c.post(f'/jobs/{j}/budget',json={'budget_usd':.5},headers=other);assert r.status_code==200 and r.json()['budget_usd']==.5,r.text  # shared: any operator may raise it
   d=await wait(c,j,{'completed'},20)
   assert 'Budget raised to 0.5' in d['log'],d['log']
   r=await c.post(f'/jobs/{j}/budget',json={'budget_usd':.6},headers=H);assert r.status_code==409,r.text
  # a stopped Worker leaves the list
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()),base_url='http://worker') as c:
   assert (await c.get('/queue',headers=H)).json()['workers']==[]
   q=(await c.post('/jobs',json=body('http://localhost/queued'),headers=H)).json()['id']  # no claim loop here: it stays queued
   r=await c.post(f'/jobs/{q}/budget',json={'budget_usd':.7},headers=H);assert r.status_code==422 and 'combined' in r.text,'a queued scan above the combined cap could never start'
   r=await c.post(f'/jobs/{q}/budget',json={'budget_usd':.6},headers=H);assert r.status_code==200,r.text
asyncio.run(api())

web=(R/'app/web.py').read_text();src=(R/'frontend/src/main.jsx').read_text()
assert '@app.post("/api/jobs/{job_id}/budget")' in web and '@app.get("/api/queue")' in web
assert 'Raise budget' in src and 'Waiting for budget room' in src and 'function WorkersPanel' in src and 'Budget in use' in src
assert 'STRIX_CONSOLE_BUDGET_CONTROL' in (R/'app/worker.py').read_text() and 'budget_control' in (R/'runtime/cli.py').read_text()
print('Passed: live budget raise (wrapper, limits, caps, privacy), queue and Workers view.')
