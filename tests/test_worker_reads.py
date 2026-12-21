"""0.14.0: the Worker serves what the Console needs from the Worker's own database (the two services have separate
databases): findings artifacts after a cursor, a summary of given jobs, and how many assessments a workspace has."""
import os,sys,pathlib,tempfile,asyncio,json
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
H={'X-Worker-Token':'w'*40,'X-Operator':'one'}
async def main():
 with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ,{'APP_ENV':'test','WORKER_TOKEN':'w'*40,'WORKER_DATA_DIR':td,'DATABASE_URL':dsn,'MAX_SCAN_BUDGET_USD':'1','PATH':os.environ['PATH']},clear=True):
  from app.worker import create_app
  from app.common import database
  app=create_app()
  async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
   with database() as db:
    for i,(ws,status,created) in enumerate((('default','completed',100.0),('default','failed',100.0),('b','completed',200.0),('default','running',300.0))):
     j=f'{i+1:032x}'
     db.execute("INSERT INTO jobs (id,owner,scan,status,created,ended,scanner_uid,workspace_id,cost_usd) VALUES (?,'one','{}',?,?,?,?,?,?)",(j,status,created,created+5,30000+i,ws,0.5*i))
     if status!='running':db.execute("INSERT INTO job_artifacts VALUES (?,'findings',?,?)",(j,json.dumps({'job':{'id':j},'findings':[{'title':'T'+str(i)}]}).encode(),created))
    db.execute("INSERT INTO job_artifacts VALUES (?,'report',?,1)",(f'{1:032x}',b'# report'))
   assert (await c.get('/findings-artifacts')).status_code==401,'Worker token required'
   r=await c.get('/findings-artifacts',params={'after':0,'limit':2},headers=H);assert r.status_code==200,r.text;page=r.json()
   assert [(x['job_id'][-1],x['created']) for x in page]==[('1',100.0),('2',100.0)] and page[0]['content']['findings'][0]['title']=='T0',page
   r=(await c.get('/findings-artifacts',params={'after':100.0,'after_id':page[-1]['job_id'],'limit':2},headers=H)).json()
   assert [x['job_id'][-1] for x in r]==['3'],'continues after the last (created, job_id) and only findings artifacts'
   assert (await c.get('/findings-artifacts',params={'limit':999},headers=H)).status_code==422
   s=(await c.get('/jobs/summary',params={'ids':f'{1:032x},{4:032x},{"9"*32},bad'},headers=H)).json()
   assert {x['id'][-1]:(x['status'],x['ended'],x['cost_usd']) for x in s}=={'1':('completed',105.0,0.0),'4':('running',305.0,1.5)},s
   assert (await c.get('/jobs/summary',params={'ids':','.join(['a'*32]*201)},headers=H)).status_code==422
   assert (await c.get('/jobs/count',params={'workspace':'default'},headers=H)).json()=={'n':3}
   assert (await c.get('/jobs/count',params={'workspace':'empty'},headers=H)).json()=={'n':0}
   import time;now=time.time();d=86400
   with database() as db:
    for i,(ws,ago,cost,tin,tout) in enumerate((('s',0.2,1.25,1000,50),('s',0.5,0.75,500,25),('s',3.4,2.0,2000,100),('s',40,9.0,1,1),('t',0.1,7.0,1,1),('s',1.5,None,None,None),('s',30.0,5.0,1,1))):
     db.execute("INSERT INTO jobs (id,owner,scan,status,created,ended,scanner_uid,workspace_id,cost_usd,input_tokens,output_tokens) VALUES (?,'one','{}','completed',?,?,?,?,?,?,?)",(f'{0xf00+i:032x}',now-ago*d,now-ago*d+60,31000+i,ws,cost,tin,tout))
    db.execute("INSERT INTO job_archives VALUES (?,'one',?)",(f'{0xf01:032x}',now))
   r=await c.get('/jobs/spend',params={'workspace':'s','days':30},headers=H);assert r.status_code==200,r.text
   assert r.json()==[{'day':0,'cost_usd':2.0,'input_tokens':1500,'output_tokens':75,'runs':2},{'day':1,'cost_usd':0.0,'input_tokens':0,'output_tokens':0,'runs':1},{'day':3,'cost_usd':2.0,'input_tokens':2000,'output_tokens':100,'runs':1}],r.json()
   # a run exactly 30 days old is outside the 30 days (no total without a bar)
   assert (await c.get('/jobs/spend',params={'workspace':'s','days':0},headers=H)).status_code==422
   assert (await c.get('/jobs/spend',params={'workspace':'s','days':367},headers=H)).status_code==422
   assert (await c.get('/jobs/spend',params={'workspace':'s'})).status_code==401
asyncio.run(main())
print('Passed: the Worker serves findings artifacts, job summaries, workspace counts and spend per day to the Console.')
