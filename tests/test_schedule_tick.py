"""0.15.0: the Console's scheduler starts due schedules once, as their owner, and pauses with a reason when a run can't
start for a lasting cause (budget, plan changed or deleted, owner away 30 days) but only skips or retries for passing ones."""
import sys,pathlib,asyncio,time
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.schedule_fixture import world
from app.schedules import next_slot
DAY=86400

async def main():
 async with world() as W:
  tick=W.app.state.run_due_schedules
  one=W.one;base=f'/api/environments/{W.env}/schedules'
  r=await one.post(base,json=W.rule(name='Daily',cadence='daily',days=[],time_of_day='07:00',timezone='UTC'));assert r.status_code==201,r.text;S=r.json()['id']
  def row():
   with W.db() as c:return dict(c.execute("SELECT * FROM schedules WHERE id=?",(S,)).fetchone())
  def due(at):
   with W.db() as c:c.execute("UPDATE schedules SET next_run=? WHERE id=?",(at,S))
  def finish_all():
   for j in W.jobs.values():j['status']='completed'
  now=time.time()
  assert await tick(now)==[],'nothing due yet'
  # due: one start as the owner, marked as a scheduled run, next slot tomorrow
  due(now-10);out=await tick(now)
  assert [o['outcome'] for o in out]==['started'] and len(W.sent)==1 and W.sent[0]['operator']=='one',out
  with W.db() as c:je=c.execute("SELECT trigger,schedule_id FROM job_environments WHERE job_id=?",(out[0]['job_id'],)).fetchone()
  assert je=={'trigger':'schedule','schedule_id':S}
  assert row()['next_run']==next_slot('daily',[],'07:00','UTC',now) and row()['last_job']==out[0]['job_id'] and row()['last_status'] is None
  finish_all()
  # the Console was down for three days: one start, not three
  due(now-3*DAY);out=await tick(now);assert len(out)==1 and len(W.sent)==2 and row()['next_run']>now
  finish_all()
  # Review Focus 2: two ticks at once start it once
  due(now-10);a,b=await asyncio.gather(tick(now),tick(now));assert len(a)+len(b)==1 and len(W.sent)==3,(a,b)
  # the previous run is still going: skip, stay on
  W.jobs[row()['last_job']]['status']='running'
  due(now-10);out=await tick(now)
  assert out[0]['outcome']=='skipped' and len(W.sent)==3 and row()['enabled'] and row()['last_status'].startswith('Skipped: the previous run was still going')
  finish_all()
  # the Worker is down: retry at the next slot, stay on
  W.fail_post=503;due(now-10);out=await tick(now);W.fail_post=None
  assert out[0]['outcome']=='retry' and row()['enabled'] and row()['next_run']>now and row()['last_status'].startswith("Couldn't start at"),row()
  # Final review 2: a provider blip (unreachable, rate limit, outage) retries at the next slot; it never turns the schedule off
  for blip in ('down',429,502):
   W.provider=blip;due(now-10);out=await tick(now);W.provider=None
   assert out[0]['outcome']=='retry' and row()['enabled'] and row()['next_run']>now,(blip,out,row())
  # a lasting provider problem (key rejected) pauses, with the reason
  W.provider=401;due(now-10);out=await tick(now);W.provider=None
  assert out[0]['outcome']=='paused' and 'rejected the API key' in row()['last_status'],row()
  await one.post(f'/api/schedules/{S}/resume')
  # the plan was edited by someone else: pause until the owner accepts it
  r=await W.two.put(f'/api/plans/{W.quick}',json={'name':'Quick','run_config':{'goal':'full','mode':'quick','budget_usd':.5,'timeout_minutes':30,'max_turns':300,'skills':[],'instructions':'Changed'}});assert r.status_code==200,r.text
  due(now-10);out=await tick(now)
  assert out[0]['outcome']=='paused' and not row()['enabled'] and row()['next_run'] is None and row()['last_status'].startswith('Plan changed by Sam on'),row()
  assert (await tick(now+60))==[],'a paused schedule is left alone'
  r=await one.post(f'/api/schedules/{S}/resume');assert r.status_code==200 and r.json()['enabled']
  due(now-10);out=await tick(now);assert out[0]['outcome']=='started' and 'Changed' in W.sent[-1]['scan']['instructions'];finish_all()
  # Review Focus 5: the owner's ceiling drops below the plan's budget: pause once, then no more calls
  r=await one.put(f'/api/schedules/{S}',json=W.rule(name='Daily',plan_id=W.deep,cadence='daily',days=[],time_of_day='07:00',timezone='UTC'));assert r.status_code==200,r.text
  with W.db() as c:c.execute("INSERT INTO operator_budgets VALUES ('one',1,2) ON CONFLICT (subject) DO UPDATE SET ceiling_budget=2")
  sent=len(W.sent);calls=len(W.calls)
  due(now-10);out=await tick(now)
  assert out[0]['outcome']=='paused' and row()['last_status']=="Budget above Alex's ceiling ($2.00)" and len(W.sent)==sent,row()
  assert len(W.calls)<=calls+1,'a doomed run asks the Worker nothing but the previous run'
  calls=len(W.calls)
  assert await tick(now+60)==[] and len(W.calls)==calls,'no retry every minute'
  with W.db() as c:c.execute("DELETE FROM operator_budgets WHERE subject='one'")
  # the owner hasn't signed in for 31 days: pause, saying since when
  r=await one.put(f'/api/schedules/{S}',json=W.rule(name='Daily',cadence='daily',days=[],time_of_day='07:00',timezone='UTC'))
  await one.post(f'/api/schedules/{S}/resume')
  with W.db() as c:c.execute("UPDATE operator_profiles SET last_sign_in=? WHERE subject='one'",(now-31*DAY,))
  due(now-10);out=await tick(now)
  assert out[0]['outcome']=='paused' and "Paused: Alex hasn't signed in since" in row()['last_status'],row()
  with W.db() as c:c.execute("UPDATE operator_profiles SET last_sign_in=? WHERE subject='one'",(now,))
  # the plan was deleted
  await one.post(f'/api/schedules/{S}/resume')
  assert (await one.delete(f'/api/plans/{W.quick}')).status_code==200
  due(now-10);out=await tick(now);assert out[0]['outcome']=='paused' and row()['last_status']=='Plan deleted'
  with W.db() as c:kinds=[r['kind'] for r in c.execute("SELECT kind FROM schedule_events WHERE schedule_id=? ORDER BY id",(S,))]
  assert {'started','skipped','paused','resumed'}<=set(kinds),kinds
 W2=(R/'app'/'web.py').read_text()
 assert 'SCHEDULES_DISABLED' in W2 and 'schedule_loop' in W2,'a background loop ticks every minute unless disabled'

asyncio.run(main())
print('Passed: due schedules start once as their owner; lasting problems pause with a reason, passing ones skip or retry.')
