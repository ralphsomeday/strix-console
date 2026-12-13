"""0.15.0: schedules. Block 1 (Task 2): web migration 13 creates the tables, and a sign-in is recorded on the profile."""
import os,sys,pathlib,time
from unittest.mock import patch
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database

def block_tables():
 with temporary_database() as dsn, patch.dict(os.environ,{'DATABASE_URL':dsn,'APP_ENV':'test'},clear=False):
  from app.common import database
  from app.migrations import apply, WEB_MIGRATIONS
  with database() as c:
   apply(c,'web',WEB_MIGRATIONS)
   cols=lambda t:{r['column_name'] for r in c.execute("SELECT column_name FROM information_schema.columns WHERE table_name=?",(t,))}
   assert {'id','workspace_id','environment_id','plan_id','name','targets','persona_ids','cadence','days','time_of_day','timezone','enabled','owner',
           'token_hash','token_hint','next_run','last_job','last_status','plan_seen','created','updated'}<=cols('schedules'),cols('schedules')
   assert {'schedule_id','job_id','at','actor','kind','detail'}<=cols('schedule_events')
   assert {'schedule_id','at'}<=cols('schedule_triggers')
   assert {'schedule_id','trigger'}<=cols('job_environments')
   assert 'last_sign_in' in cols('operator_profiles') and 'updated_by' in cols('assessment_plans')
   from app.web import record_sign_in
   record_sign_in(c,'one','Alex')
   row=c.execute("SELECT display_name,last_sign_in FROM operator_profiles WHERE subject='one'").fetchone()
   assert row['display_name']=='Alex' and abs(row['last_sign_in']-time.time())<5
   record_sign_in(c,'one','Alex M')
   assert c.execute("SELECT display_name FROM operator_profiles WHERE subject='one'").fetchone()['display_name']=='Alex M'
 W=(R/'app'/'web.py').read_text()
 cb=W[W.index('async def callback'):W.index('return RedirectResponse(destination',W.index('async def callback'))] if 'async def callback' in W else W
 assert 'record_sign_in(c,' in cb,'the OIDC callback records the sign-in'

async def block_crud():
 import asyncio
 from tests.schedule_fixture import world
 from app.schedules import next_slot
 async with world() as W:
  one,two=W.one,W.two;E=W.env
  base=f'/api/environments/{E}/schedules'
  # Review Focus 4: a time already past today is never run straight away
  past=time.strftime('%H:%M',time.gmtime(time.time()-60))
  r=await one.post(base,json=W.rule(name='Daily',cadence='daily',days=[],time_of_day=past,timezone='UTC'));assert r.status_code==201,r.text;daily=r.json()
  assert daily['next_run']>time.time()+3600 and daily['next_run']==next_slot('daily',[],past,'UTC',time.time()-5) or daily['next_run']>time.time(),daily
  assert daily['enabled'] and daily['owner_name']=='Alex' and daily['can_edit'] and daily['has_token'] is False and daily['plan_name']=='Quick'
  r=await one.post(base,json=W.rule());assert r.status_code==201;weekly=r.json()
  assert time.gmtime(weekly['next_run']).tm_wday==0 or time.gmtime(weekly['next_run']+3600).tm_wday==0
  r=await one.post(base,json=W.rule(name='CI only',cadence='ci',days=[]));assert r.status_code==201 and r.json()['next_run'] is None
  async def err(body,code,msg):
   r=await one.post(base,json=body);assert r.status_code==code and msg in r.text,(r.status_code,r.text)
  await err(W.rule(name='R',plan_id=W.repo),422,"Schedules can't use repository plans yet: GitHub sign-ins expire after a few hours")
  await err(W.rule(name='T',targets=['http://b.localhost/']),422,"Only this environment's targets")
  await err(W.rule(name='P',persona_ids=[W.persona2]),422,'Personas must belong to this environment')
  await err(W.rule(name='O',plan_id=W.other_plan),404,'Assessment plan not found')
  await err(W.rule(name='weekly dev'),422,'A schedule with this name already exists')
  await err(W.rule(name='X',time_of_day='7am'),422,'Use a time like 07:00')
  await err(W.rule(name='X',timezone='Mars/Base'),422,'Unknown timezone')
  await err(W.rule(name='X',days=[]),422,'Pick at least one day')
  await err(W.rule(name='',),422,'')
  with W.db() as c:
   for i in range(17):c.execute("INSERT INTO schedules (id,workspace_id,environment_id,plan_id,name,targets,persona_ids,cadence,time_of_day,timezone,enabled,owner,plan_seen,created,updated) VALUES (?,?,?,?,?,'[]','[]','ci','07:00','UTC',false,'one',0,0,0)",('fill'+str(i),'default',E,W.quick,'fill'+str(i)))
  await err(W.rule(name='21st'),422,'A workspace can have at most 20 schedules')
  with W.db() as c:c.execute("DELETE FROM schedules WHERE id LIKE ?",('fill%',))
  # another operator sees it, can turn it off, cannot change it
  r=await two.get(base);assert r.status_code==200;mine=[x for x in r.json() if x['id']==weekly['id']][0]
  assert mine['can_edit'] is False and mine['owner_name']=='Alex'
  for call in (two.put(f"/api/schedules/{weekly['id']}",json=W.rule(name='Hijack')),two.delete(f"/api/schedules/{weekly['id']}"),two.post(f"/api/schedules/{weekly['id']}/resume")):
   r=await call;assert r.status_code==403 and 'Only Alex can change this schedule' in r.text,r.text
  r=await two.post(f"/api/schedules/{weekly['id']}/off");assert r.status_code==200 and r.json()['enabled'] is False and r.json()['next_run'] is None
  with W.db() as c:ev=c.execute("SELECT actor,kind FROM schedule_events WHERE schedule_id=? ORDER BY id DESC",(weekly['id'],)).fetchone()
  assert ev=={'actor':'two','kind':'turned_off'},ev
  r=await one.post(f"/api/schedules/{weekly['id']}/resume");assert r.status_code==200 and r.json()['enabled'] and r.json()['next_run']>time.time()
  r=await one.put(f"/api/schedules/{weekly['id']}",json=W.rule(name='Weekly Dev (Mon)',days=[0,3]));assert r.status_code==200 and r.json()['days']==[0,3] and r.json()['name']=='Weekly Dev (Mon)'
  # an environment with schedules can't be deleted
  r=await one.delete(f'/api/environments/{E}');assert r.status_code==409 and 'Delete its schedules first' in r.text
  # Final review 1: nor can the application holding it (a 409 with the reason, not a 500), and nothing is deleted
  r=await one.delete(f'/api/applications/{W.app_id}');assert r.status_code==409 and 'Delete its schedules first' in r.text,r.text
  assert any(a['id']==W.app_id for a in (await one.get('/api/applications')).json())
  for x in (await one.get(base)).json():assert 'token_hash' not in x
  r=await one.delete(f"/api/schedules/{daily['id']}");assert r.status_code==200
  assert daily['id'] not in [x['id'] for x in (await one.get(base)).json()]
  # a manual run still works and is marked manual
  r=await one.post(f'/api/environments/{E}/run',json={'plan_id':W.quick,'targets':['http://localhost/']});assert r.status_code==202,r.text
  with W.db() as c:assert c.execute("SELECT trigger FROM job_environments WHERE job_id=?",(r.json()['id'],)).fetchone()['trigger'] in (None,'manual')
  # another workspace's schedules are not listed there
  assert (await one.get(base,headers={'X-Workspace':W.B})).status_code==404

block_tables()
import asyncio;asyncio.run(block_crud())
print('Passed: schedules: tables, sign-ins recorded, CRUD with owner-only changes, anyone can turn one off.')
