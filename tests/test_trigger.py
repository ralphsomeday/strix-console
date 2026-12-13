"""0.15.0: a schedule's CI trigger. Its token (shown once, stored as a hash) starts a run as the schedule's owner and reads
that run's status; it opens nothing else: not another schedule, not another run, not the rest of the API."""
import sys,pathlib,asyncio,time,hashlib,json
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.schedule_fixture import world, BASE

async def main():
 async with world() as W:
  one,two,anon=W.one,W.two,W.anon;base=f'/api/environments/{W.env}/schedules'
  A=(await one.post(base,json=W.rule(name='CI A',cadence='ci',days=[]))).json()['id']
  B=(await one.post(base,json=W.rule(name='Nightly B',cadence='daily',days=[]))).json()['id']
  # only the owner makes a token; it is shown once with a ready-made curl line
  assert (await two.post(f'/api/schedules/{A}/token')).status_code==403
  r=await one.post(f'/api/schedules/{A}/token');assert r.status_code==200,r.text;ta=r.json()
  assert ta['token'].startswith('strix_trg_') and ta['hint']==ta['token'][-4:]
  assert ta['snippet']==f'curl -fsS -X POST "{BASE}/api/trigger/{A}" -H "Authorization: Bearer $STRIX_TRIGGER_TOKEN"'
  tb=(await one.post(f'/api/schedules/{B}/token')).json()['token']
  listed=(await one.get(base)).json();a=[x for x in listed if x['id']==A][0]
  assert a['has_token'] and a['token_hint']==ta['hint'] and 'token' not in a and ta['token'] not in json.dumps(listed)
  with W.db() as c:
   assert c.execute("SELECT token_hash FROM schedules WHERE id=?",(A,)).fetchone()['token_hash']==hashlib.sha256(ta['token'].encode()).hexdigest()
   for t in ('schedules','schedule_events','schedule_triggers','job_environments'):
    assert ta['token'] not in json.dumps([dict(x) for x in c.execute(f'SELECT * FROM {t}')],default=str),t
  bearer=lambda t:{'Authorization':'Bearer '+t}
  # no token, a wrong token, another schedule's token: the same 401, nothing started
  for h in ({},bearer('strix_trg_nope'),bearer(tb)):
   r=await anon.post(f'/api/trigger/{A}',headers=h);assert r.status_code==401 and r.json()['detail']=='Invalid trigger token',r.text
  assert (await anon.post('/api/trigger/'+'f'*32,headers=bearer(ta['token']))).status_code==401
  assert W.sent==[]
  # the right token: a run as the owner, no session needed
  r=await anon.post(f'/api/trigger/{A}',headers=bearer(ta['token']));assert r.status_code==202,r.text;run=r.json()
  assert W.sent[-1]['operator']=='one' and run['status_url']==f"/api/trigger/{A}/runs/{run['id']}" and run['url']==f"{BASE}/app/assessments/{run['id']}"
  with W.db() as c:assert c.execute("SELECT trigger,schedule_id FROM job_environments WHERE job_id=?",(run['id'],)).fetchone()=={'trigger':'ci','schedule_id':A}
  r=await anon.get(run['status_url'],headers=bearer(ta['token']));assert r.status_code==200 and r.json()['status']=='queued' and r.json()['url']==run['url'],r.text
  # Review Focus 3: B's token never reads A's run, A's token never reads a run that isn't A's
  assert (await anon.get(run['status_url'],headers=bearer(tb))).status_code==401
  manual=(await one.post(f'/api/environments/{W.env}/run',json={'plan_id':W.quick,'targets':['http://localhost/']})).json()['id']
  assert (await anon.get(f'/api/trigger/{A}/runs/{manual}',headers=bearer(ta['token']))).status_code==404
  # the token opens nothing else
  assert (await anon.get('/api/applications',headers=bearer(ta['token']))).status_code==401
  # overlap: the previous run is still going
  W.jobs[run['id']]['status']='running'
  r=await anon.post(f'/api/trigger/{A}',headers=bearer(ta['token']));assert r.status_code==409 and r.json()=={'detail':'The previous run is still going','id':run['id']},r.text
  W.jobs[run['id']]['status']='completed'
  # at most 10 an hour
  for i in range(7):
   r=await anon.post(f'/api/trigger/{A}',headers=bearer(ta['token']));assert r.status_code==202,(i,r.text);W.jobs[r.json()['id']]['status']='completed'
  r=await anon.post(f'/api/trigger/{A}',headers=bearer(ta['token']));assert r.status_code==202;W.jobs[r.json()['id']]['status']='completed'
  r=await anon.post(f'/api/trigger/{A}',headers=bearer(ta['token']));assert r.status_code==429 and 'at most 10 an hour' in r.text,r.text
  with W.db() as c:c.execute("DELETE FROM schedule_triggers")
  # a schedule that is off says why
  await two.post(f'/api/schedules/{A}/off')
  r=await anon.post(f'/api/trigger/{A}',headers=bearer(ta['token']));assert r.status_code==409 and r.json()['detail'].startswith('This schedule is off: Turned off by Sam'),r.text
  await one.post(f'/api/schedules/{A}/resume')
  # a timed schedule can be triggered too, and its timed next run is left alone
  with W.db() as c:nb=c.execute("SELECT next_run FROM schedules WHERE id=?",(B,)).fetchone()['next_run']
  assert (await anon.post(f'/api/trigger/{B}',headers=bearer(tb))).status_code==202
  with W.db() as c:assert c.execute("SELECT next_run FROM schedules WHERE id=?",(B,)).fetchone()['next_run']==nb
  # rotate: the old token stops working; revoke: no token works
  new=(await one.post(f'/api/schedules/{A}/token')).json()['token']
  assert (await anon.post(f'/api/trigger/{A}',headers=bearer(ta['token']))).status_code==401
  assert (await anon.post(f'/api/trigger/{A}',headers=bearer(new))).status_code==202
  assert (await two.delete(f'/api/schedules/{A}/token')).status_code==403
  assert (await one.delete(f'/api/schedules/{A}/token')).status_code==200
  assert (await anon.post(f'/api/trigger/{A}',headers=bearer(new))).status_code==401
  with W.db() as c:kinds=[r['kind'] for r in c.execute("SELECT kind FROM schedule_events WHERE schedule_id=? ORDER BY id",(A,))]
  assert kinds.count('token_created')==2 and 'token_revoked' in kinds

async def new_since():
 """Task 6: a scheduled or CI run says who it ran as, and what it found that the schedule's previous run did not."""
 async with world() as W:
  one,anon=W.one,W.anon
  A=(await one.post(f'/api/environments/{W.env}/schedules',json=W.rule(name='CI A',cadence='ci',days=[]))).json()['id']
  tok=(await one.post(f'/api/schedules/{A}/token')).json()['token'];h={'Authorization':'Bearer '+tok}
  j1=(await anon.post(f'/api/trigger/{A}',headers=h)).json()['id'];W.jobs[j1]|={'status':'completed','ended':time.time()}
  j2=(await anon.post(f'/api/trigger/{A}',headers=h)).json()['id'];W.jobs[j2]|={'status':'completed','ended':time.time()}
  manual=(await one.post(f'/api/environments/{W.env}/run',json={'plan_id':W.quick,'targets':['http://localhost/']})).json()['id']
  now=time.time()
  with W.db() as c:
   c.execute("UPDATE job_environments SET created=created-10 WHERE job_id=?",(j1,))
   for fid,sev in (('f1','high'),('f2','low')):
    c.execute("INSERT INTO findings (id,workspace_id,application_id,environment_id,scope_key,match_key,title,severity,status,first_seen,last_seen) VALUES (?,'default',?,?,?,?,?,?,'open',?,?)",(fid,W.app_id,W.env,'env:'+W.env,'k'+fid,'T'+fid,sev,now,now))
   for fid,job in (('f1',j1),('f1',j2),('f2',j2),('f1',manual)):
    c.execute("INSERT INTO finding_occurrences VALUES (?,?,'high','{}'::jsonb,?)",(fid,job,now))
  d=(await one.get('/api/jobs/'+j2)).json()
  assert d['trigger']=={'kind':'ci','schedule_id':A,'schedule_name':'CI A','runs_as':'Alex'},d.get('trigger')
  assert d['new_since_previous']=={'count':1,'finding_ids':['f2'],'previous_job':j1},d.get('new_since_previous')
  d=(await one.get('/api/jobs/'+j1)).json();assert d['new_since_previous']=={'count':1,'finding_ids':['f1'],'previous_job':None}
  d=(await one.get('/api/jobs/'+manual)).json();assert d['trigger']['kind']=='manual' and 'new_since_previous' not in d
  listed={x['id']:x for x in (await one.get('/api/jobs')).json()};assert listed[j2]['trigger']['kind']=='ci' and listed[manual]['trigger']['kind']=='manual'
  r=(await anon.get(f'/api/trigger/{A}/runs/{j2}',headers=h)).json()
  assert r['findings']=={'new':1,'total':2,'by_severity':{'critical':0,'high':1,'medium':0,'low':1,'info':0}},r
  assert [x['id'] for x in (await one.get('/api/findings?ids=f2')).json()]==['f2']
  assert {x['id'] for x in (await one.get('/api/findings?ids=f1,f2')).json()}=={'f1','f2'}

asyncio.run(main())
asyncio.run(new_since())
print('Passed: CI trigger tokens start and read only their own schedule\'s runs, at most 10 an hour, shown once and stored hashed.')
