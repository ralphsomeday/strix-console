"""Stage 3: leased Postgres queue, recovery that spares live leases, credentials in Postgres, running-budget cap."""
import os,sys,pathlib,tempfile,asyncio,json,time,uuid
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
from app.migrations import apply,WORKER_MIGRATIONS

with temporary_database() as dsn, patch.dict(os.environ,{'DATABASE_URL':dsn},clear=False):
 from app.common import database
 from app.jobqueue import claim,heartbeat,recover_expired,LEASE_SECONDS
 with database() as c:apply(c,'worker',WORKER_MIGRATIONS)
 n=[0]
 def job(status='queued',budget=1.0,created=None,lease=None,worker=None,creds=True):
  n[0]+=1;j=uuid.uuid4().hex
  with database() as c:
   c.execute("INSERT INTO jobs (id,owner,scan,status,created,scanner_uid,budget_usd,lease_until,worker_id) VALUES (?,?,?,?,?,?,?,?,?)",
             (j,'one',json.dumps({'target':'https://a.example','budget_usd':budget}),status,created or time.time()+n[0],20000+n[0],budget,lease,worker))
   if creds:c.execute("INSERT INTO job_credentials VALUES (?,?,?)",(j,b'sealed',time.time()))
  return j
 def status(j):
  with database() as c:return c.execute("SELECT status FROM jobs WHERE id=?",(j,)).fetchone()['status']
 def has_creds(j):
  with database() as c:return c.execute("SELECT count(*) AS n FROM job_credentials WHERE job_id=?",(j,)).fetchone()['n']==1
 t=time.time()
 # two workers race for two queued jobs -> each gets one, never the same
 a,b=job(),job()
 with database() as c1:x=claim(c1,'w1',budget_cap=None,now=t)
 with database() as c2:y=claim(c2,'w2',budget_cap=None,now=t)
 assert {x['id'],y['id']}=={a,b} and x['id']!=y['id'] and x['worker_id']=='w1'
 with database() as c:assert claim(c,'w3',budget_cap=None,now=t) is None
 # a live lease survives another Worker's recovery; an expired one becomes interrupted and loses its credentials
 assert status(a)=='running' and has_creds(a)
 with database() as c:assert recover_expired(c,now=t+10)==0
 assert status(a)=='running'
 with database() as c:assert recover_expired(c,now=t+LEASE_SECONDS+1)==2
 assert status(a)=='interrupted' and not has_creds(a) and status(b)=='interrupted'
 # heartbeat extends only the caller's own leases and reports cancel requests
 h1,h2=job(),job()
 with database() as c:claim(c,'w1',budget_cap=None,now=t);claim(c,'w2',budget_cap=None,now=t)
 with database() as c:c.execute("UPDATE jobs SET cancel_requested=TRUE WHERE id=?",(h1,))
 with database() as c:assert heartbeat(c,'w1',now=t+50)==[h1]
 with database() as c:assert recover_expired(c,now=t+LEASE_SECONDS+5)==1
 assert status(h2)=='interrupted' and status(h1)=='running'
 with database() as c:c.execute("UPDATE jobs SET status='completed' WHERE id=?",(h1,))
 # a queued job is never interrupted by recovery; a queued job without credentials (from before this release) is
 q=job();old=job(creds=False)
 with database() as c:assert recover_expired(c,now=t+999)==1
 assert status(q)=='queued' and status(old)=='interrupted'
 with database() as c:c.execute("UPDATE jobs SET status='cancelled' WHERE id=?",(q,))
 # budget cap 60, running 10+20: the oldest queued (30) fits exactly; then a 50 waits (FIFO, nothing behind it jumps)
 r1=job('running',10,lease=t+60,worker='w9');r2=job('running',20,lease=t+60,worker='w9')
 fits=job(budget=30);big=job(budget=50);small=job(budget=1)
 with database() as c:assert claim(c,'w1',budget_cap=60,now=t)['id']==fits
 with database() as c:assert claim(c,'w1',budget_cap=60,now=t) is None
 assert status(big)=='queued' and status(small)=='queued'
 with database() as c:c.execute("UPDATE jobs SET status='completed' WHERE id IN (?,?,?)",(r1,r2,fits))
 with database() as c:assert claim(c,'w1',budget_cap=60,now=t)['id']==big
 with database() as c:assert claim(c,'w1',budget_cap=None,now=t)['id']==small
 # after a database outage every lease is stale: a Worker seen recently keeps its scans; an orphaned scan is reported back
 from app.jobqueue import lost_jobs
 alive=job('running',1,lease=t-5,worker='w-alive');gone=job('running',1,lease=t-5,worker='w-gone')
 with database() as c:
  c.execute("INSERT INTO workers VALUES (?,?,?,?)",('w-alive',1,t-3600,t+LEASE_SECONDS))
  c.execute("INSERT INTO workers VALUES (?,?,?,?)",('w-gone',1,t-3600,t-3600))
 with database() as c:recover_expired(c,now=t+LEASE_SECONDS+1)
 assert status(alive)=='running' and status(gone)=='interrupted','a Worker that is still checking in keeps its scans'
 with database() as c:assert lost_jobs(c,'w-gone',[gone])==[gone] and lost_jobs(c,'w-alive',[alive])==[]

from tests.test_artifacts import H,env,body
async def api():
 with tempfile.TemporaryDirectory() as td,temporary_database() as dsn:
  with patch.dict(os.environ,env(td,dsn)|{'MAX_TOTAL_RUNNING_BUDGET':'0.5','MAX_QUEUED_SCANS':'2'},clear=True):
   from app.worker import create_app
   from app.common import database,total_budget_cap,max_queued_scans
   assert total_budget_cap()==0.5 and max_queued_scans()==2
   app=create_app()   # no lifespan: nothing is executed
   async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
    r=await c.post('/jobs',json=body('http://localhost/')|{'budget_usd':.6},headers=H)
    assert r.status_code==422 and 'combined running-budget cap of $0.50' in r.text,r.text
    hk=H|{'X-LLM-API-Key':'test-key-only-never-sent','X-LLM-Model':'openai/test'}
    j=(await c.post('/jobs',json=body('http://localhost/'),headers=hk)).json()['id']
    with database() as db:
     sealed=bytes(db.execute("SELECT sealed FROM job_credentials WHERE job_id=?",(j,)).fetchone()['sealed'])
    assert b'test-key' not in sealed and not (pathlib.Path(td)/'secrets'/j).exists(),'credentials live sealed in Postgres, not on local disk'
    assert (await c.post('/jobs',json=body('http://localhost/'),headers=H)).status_code==202
    assert (await c.post('/jobs',json=body('http://localhost/'),headers=H)).status_code==429
    d=(await c.post('/jobs/'+j+'/cancel',headers=H)).json()
    assert d['status']=='cancelled'
    with database() as db:
     row=db.execute("SELECT cancel_requested FROM jobs WHERE id=?",(j,)).fetchone()
     assert row['cancel_requested'] and db.execute("SELECT count(*) AS n FROM job_credentials WHERE job_id=?",(j,)).fetchone()['n']==0
    assert 'worker_id' in d
   with patch.dict(os.environ,{'MAX_TOTAL_RUNNING_BUDGET':''}):assert total_budget_cap() is None
   # a restarted Worker leaves queued jobs queued (old behaviour: everything interrupted)
   with database() as db:assert db.execute("SELECT count(*) AS n FROM jobs WHERE status='queued'").fetchone()['n']==1
   create_app()
   with database() as db:assert db.execute("SELECT count(*) AS n FROM jobs WHERE status='queued'").fetchone()['n']==1
   # older finished runs get severity counts from their stored step map: zeros when it shows no findings, unknown otherwise
   import uuid as _u
   with database() as db:
    for name,agents in (('clean',[{'findings':0}]),('dirty',[{'findings':2}]),('new',None)):
     db.execute("INSERT INTO jobs (id,owner,scan,status,created,scanner_uid) VALUES (?,?,?,?,?,?)",(name,'one',json.dumps({'target':'https://a.example','budget_usd':1}),'completed',1.0,30000+len(name)*7+ord(name[0])))
     content={'agents':agents} if agents is not None else {'agents':[],'severities':{'critical':1,'high':0,'medium':0,'low':0}}
     db.execute("INSERT INTO job_artifacts VALUES (?,?,?,?)",(name,'agent_map',json.dumps(content).encode(),1.0))
   create_app()
   with database() as db:
    got={r['id']:r['severities'] for r in db.execute("SELECT id,severities FROM jobs WHERE id IN ('clean','dirty','new')")}
   assert got=={'clean':{'critical':0,'high':0,'medium':0,'low':0},'dirty':None,'new':{'critical':1,'high':0,'medium':0,'low':0}},got
asyncio.run(api())
print('Passed: leased claims, live leases survive recovery, credentials in Postgres, FIFO budget cap, queue limit.')
