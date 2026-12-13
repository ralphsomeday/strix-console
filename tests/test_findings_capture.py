"""0.14: the Worker keeps each scan's findings (only the fields worth tracking), scrubbed, for every end status.
Uses the fixture executor only: no scan, no target request."""
import os,sys,pathlib,tempfile,asyncio,json
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
from app.findings import sanitise, KEEP
assert sanitise({'a':1})==[] and sanitise('x')==[] and sanitise(None)==[]
assert len(sanitise([{'title':'t','severity':'High'}]*900))==500
f=sanitise([{'title':'IDOR','severity':'High','poc_script_code':'x','endpoint':'/api/orders/42','cvss':8.1,'cwe':['bad']}])[0]
assert f=={'title':'IDOR','severity':'high','endpoint':'/api/orders/42','cvss':8.1},f
assert sanitise([{'title':'x','severity':'urgent'},'not a dict',{'title':'y','description':'d'*9000}])==[{'title':'x','severity':'low'},{'title':'y','description':'d'*4000}]
assert sanitise([{'title':'b','cvss':True}])==[{'title':'b'}],'booleans are not numbers'
assert 'poc_script_code' not in KEEP and 'remediation_steps' in KEEP
H={'X-Worker-Token':'w'*40,'X-Workspace':'default','X-Operator':'one','X-Approved-Target':'localhost'}
def env(td,dsn):return {'APP_ENV':'test','FIXTURE_EXECUTOR':'1','WORKER_TOKEN':'w'*40,'WORKER_DATA_DIR':td,'DATABASE_URL':dsn,'MAX_SCAN_BUDGET_USD':'1','PATH':os.environ['PATH']}
async def wait(c,j,seconds=15):
 import time
 end=time.time()+seconds
 while time.time()<end:
  d=(await c.get('/jobs/'+j,headers=H)).json()
  if d['status'] not in ('queued','running'):return d
  await asyncio.sleep(.1)
 raise AssertionError('stuck')
async def main():
 with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ,env(td,dsn),clear=True):
  from app.worker import create_app
  from app.common import database
  app=create_app()
  async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
   ids={}
   for t in ('http://localhost/findings','http://localhost/findings-symlink'):
    ids[t]=(await c.post('/jobs',json={'target':t,'budget_usd':.1,'authorized':True,'mode':'quick','timeout_minutes':1},headers=H)).json()['id']
    d=await wait(c,ids[t])
   with database() as db:
    get=lambda j:db.execute("SELECT content FROM job_artifacts WHERE job_id=? AND kind='findings'",(j,)).fetchone()
    row=get(ids['http://localhost/findings']);assert row,'findings stored'
    data=json.loads(bytes(row['content']))
    assert set(data['job'])=={'id','status','ended','workspace_id','targets'} and data['job']['workspace_id']=='default' and data['job']['targets']==['http://localhost/findings'],data['job']
    assert [x['title'] for x in data['findings']]==['IDOR on orders','Reflected XSS'] and data['findings'][0]['severity']=='high'
    assert 'poc_script_code' not in json.dumps(data) and 'http_exchange' not in json.dumps(data),'PoC and evidence are dropped'
    assert get(ids['http://localhost/findings-symlink']) is None,'a symlinked vulnerabilities.json is ignored'
    detail=db.execute("SELECT content FROM job_artifacts WHERE job_id=? AND kind='findings_detail'",(ids['http://localhost/findings'],)).fetchone()
    assert detail,'reproduction details are kept with the run (0.14.12)'
    dd=json.loads(bytes(detail['content']))['findings'][0]
    assert dd['poc_script_code'].startswith('curl -s https://localhost/api/orders/42') and dd['technical_analysis'] and dd['fix_verification']=='The same request returns 404'
    assert dd['code_locations']==['api/orders.py:10-14'] and 'http_exchange' not in dd
   r=await c.get('/jobs/'+ids['http://localhost/findings']+'/findings-detail',headers=H)
   assert r.status_code==200 and r.json()['findings'][0]['poc_description'],r.text[:200]
   assert (await c.get('/jobs/'+ids['http://localhost/findings']+'/findings-detail',headers={k:v for k,v in H.items() if k!='X-Worker-Token'})).status_code==401,'only the Console can read reproduction details'
asyncio.run(main())
W=(R/'app'/'worker.py').read_text()
assert 'redact_json(findings.sanitise_detail(records), scrub_values.get(job_id, {}))' in W,'reproduction details are redacted like everything else'
print('Passed: findings are kept per scan, trimmed to the tracked fields, scrubbed, and symlinks are ignored.')
