"""0.15.0: a schedule's next slot follows local wall-clock time (DST included), CI tokens are stored only as hashes, and
'new since the last run' means findings the schedule's previous run did not report."""
import os,sys,pathlib
from datetime import datetime
from zoneinfo import ZoneInfo
from unittest.mock import patch
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from app.schedules import next_slot,validate_rule,new_token,token_matches,new_since_previous
from tests.pg import temporary_database
ams=ZoneInfo('Europe/Amsterdam');ts=lambda *a:datetime(*a,tzinfo=ams).timestamp()
assert next_slot('weekly',[0,3],'07:00','Europe/Amsterdam',ts(2026,12,14,7,0))==ts(2026,12,17,7,0),'strictly after'
assert next_slot('daily',[],'07:00','Europe/Amsterdam',ts(2026,12,14,9,0))==ts(2026,12,15,7,0),'a time already past today waits for tomorrow'
assert next_slot('daily',[],'07:00','Europe/Amsterdam',ts(2026,12,14,6,0))==ts(2026,12,14,7,0)
dst=next_slot('weekly',[0],'07:00','Europe/Amsterdam',ts(2026,3,24,8,0))
assert datetime.fromtimestamp(dst,ams).hour==7 and datetime.fromtimestamp(dst,ams).day==30,'DST keeps 07:00 local'
assert datetime.fromtimestamp(next_slot('daily',[],'07:00','Europe/Amsterdam',ts(2026,10,24,8,0)),ams).hour==7
assert next_slot('ci',[],'07:00','Europe/Amsterdam',0) is None
validate_rule('weekly',[0,6],'23:59','UTC');validate_rule('ci',[],'07:00','Europe/Amsterdam')
for bad in [('weekly',[],'07:00','UTC'),('daily',[],'7am','UTC'),('daily',[],'24:00','UTC'),('daily',[],'07:00','Mars/Base'),('weekly',[7],'07:00','UTC'),('hourly',[],'07:00','UTC')]:
 try:validate_rule(*bad);raise SystemExit('accepted '+str(bad))
 except ValueError:pass
t,h,hint=new_token()
assert t.startswith('strix_trg_') and len(h)==64 and hint==t[-4:] and t not in h
assert token_matches(t,h) and not token_matches(t+'x',h) and not token_matches(t,None) and not token_matches('',h)
with temporary_database() as dsn, patch.dict(os.environ,{'DATABASE_URL':dsn}):
 from app.common import database
 from app.migrations import apply,WEB_MIGRATIONS
 with database() as c:
  apply(c,'web',WEB_MIGRATIONS)
  ws=c.execute('SELECT id FROM workspaces LIMIT 1').fetchone()['id']
  for f in ('f1','f2','f3'):c.execute("INSERT INTO findings (id,workspace_id,scope_key,match_key,status) VALUES (?,?,?,?, 'open')",(f,ws,'s',f))
  for f,j in (('f1','j1'),('f1','j2'),('f2','j2'),('f3','j2')):c.execute('INSERT INTO finding_occurrences (finding_id,job_id) VALUES (?,?)',(f,j))
  assert sorted(new_since_previous(c,'j2','j1'))==['f2','f3']
  assert sorted(new_since_previous(c,'j2',None))==['f1','f2','f3']
  assert new_since_previous(c,'j1','j2')==[]
print('Passed: schedule slots follow local time across DST, tokens are hashed, and "new" means not in the previous run.')
