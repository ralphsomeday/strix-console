"""Smoke test for a deployed Worker in a TEST environment. Fixture executor only: no scan, no request to any target.

Run inside the Worker container:  python tests/railway_smoke.py [WORKER_URL]
Reads WORKER_TOKEN. Refuses to run unless APP_ENV=test and FIXTURE_EXECUTOR=1.
Pass --report JOB_ID to only re-download an earlier job's report (after a redeploy).
"""
import json,os,sys,time,urllib.request,urllib.error
if os.environ.get('APP_ENV')!='test' or os.environ.get('FIXTURE_EXECUTOR')!='1':
 sys.exit('Refusing: this smoke test only runs where APP_ENV=test and FIXTURE_EXECUTOR=1.')
argv=sys.argv[1:];REPORT=None
if '--report' in argv:
 i=argv.index('--report');REPORT=argv[i+1];del argv[i:i+2]
args=argv
URL=(args[0] if args else f"http://localhost:{os.environ.get('PORT','8080')}").rstrip('/')
H={'X-Worker-Token':os.environ['WORKER_TOKEN'],'X-Operator':'smoke-test','X-Approved-Target':'localhost','Content-Type':'application/json'}
def call(method,path,body=None):
 req=urllib.request.Request(URL+path,method=method,headers=H,data=json.dumps(body).encode() if body is not None else None)
 try:
  with urllib.request.urlopen(req,timeout=30) as r:return r.status,r.read()
 except urllib.error.HTTPError as e:return e.code,e.read()
def submit(target):
 s,b=call('POST','/jobs',{'target':target,'budget_usd':.1,'authorized':True,'mode':'quick','timeout_minutes':1})
 assert s==202,(s,b);return json.loads(b)['id']
def wait(j,statuses,seconds=60):
 end=time.time()+seconds
 while time.time()<end:
  d=json.loads(call('GET','/jobs/'+j)[1])
  if d['status'] in statuses:return d
  time.sleep(.5)
 raise AssertionError(f'job {j} stuck at {d["status"]}')
if REPORT:
 s,b=call('GET',f'/jobs/{REPORT}/report');assert s==200 and b.startswith(b'INTEGRATION TEST FIXTURE'),(s,b[:200])
 print(f'Passed: report for {REPORT} still downloads ({len(b)} bytes).');sys.exit()
s,b=call('GET','/healthz');assert s==200,(s,b)
j=submit('http://localhost/')
t=time.time()
while json.loads(call('GET','/jobs')[1]) and j not in json.dumps(json.loads(call('GET','/jobs')[1])):
 assert time.time()-t<2,'job not visible in /jobs within 2 s';time.sleep(.1)
wait(j,{'completed'})
s,b=call('GET',f'/jobs/{j}/report');assert s==200 and b.startswith(b'INTEGRATION TEST FIXTURE'),(s,b[:200])
k=submit('http://localhost/cancel');wait(k,{'running'})
s,b=call('POST',f'/jobs/{k}/cancel');assert s==200,(s,b)
assert wait(k,{'cancelled'},20)['status']=='cancelled'
print(f'Passed: submitted, queued, completed, report downloaded, cancelled. Report job: {j}')
