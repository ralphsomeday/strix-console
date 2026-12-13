"""Stage 2: several targets, instructions, skills and a configurable step limit (default 500)."""
import os,sys,pathlib,tempfile,asyncio
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from pathlib import Path
from fastapi import HTTPException
from app.common import ScanInput,enforce_scope
from app.strix_cmd import build_strix_command,available_skills

s=ScanInput(target='https://a.example',budget_usd=1,authorized=True)
assert s.targets==['https://a.example'] and s.target=='https://a.example' and s.max_turns==500
s=ScanInput(targets=['https://a.example','https://b.example'],budget_usd=1,authorized=True)
assert s.target=='https://a.example'
for bad in (dict(targets=[]),dict(targets=['ftp://x']),dict(targets=['https://a.example']*11),dict(target='https://a.example',instructions='x'*8001),dict(target='https://a.example',max_turns=5001)):
 try:ScanInput(budget_usd=1,authorized=True,**bad);raise AssertionError(bad)
 except ValueError:pass
cmd=build_strix_command(ScanInput(targets=['https://a.example','https://b.example'],budget_usd=2,authorized=True,mode='deep',max_turns=120,skills=['vulnerabilities/idor']),executable='strix',instruction_file=Path('/x/i.txt'),source=Path('/w/source'))
assert cmd[:2]==['strix','-n'] and cmd.count('--target')==3 and cmd[cmd.index('--max-turns')+1]=='120'
assert cmd[cmd.index('--instruction-file')+1]=='/x/i.txt' and cmd[cmd.index('--skills')+1]=='idor' and '40' not in cmd
plain=build_strix_command(ScanInput(target='https://a.example',budget_usd=1,authorized=True),executable='strix',instruction_file=None,source=None)
assert '--instruction-file' not in plain and '--skills' not in plain
def refused(scan,hosts,code=422):
 try:enforce_scope(scan,hosts=hosts);raise AssertionError('accepted')
 except HTTPException as e:assert e.status_code==code,(e.status_code,e.detail);return e.detail
refused(ScanInput(targets=['https://a.example','https://evil.example'],budget_usd=.5,authorized=True),['a.example'],403)
assert ScanInput(target='https://a.example',budget_usd=.5,authorized=True,max_turns=5000).max_turns==5000
from app.common import max_agent_turns
with patch.dict(os.environ,{'MAX_AGENT_TURNS':'5000'}):assert max_agent_turns()==5000
with patch.dict(os.environ,{'MAX_AGENT_TURNS':'99999'}):assert max_agent_turns()==5000
with patch.dict(os.environ,{'MAX_AGENT_TURNS':''}):assert max_agent_turns()==500
with patch.dict(os.environ,{'MAX_AGENT_TURNS':'100'}):
 assert '100 steps' in refused(ScanInput(target='https://a.example',budget_usd=.5,authorized=True,max_turns=101),['a.example'])
with tempfile.TemporaryDirectory() as td:
 root=Path(td)
 for p in ['vulnerabilities/idor.md','frameworks/nextjs.md','scan_modes/deep.md','README.md']:(root/p).parent.mkdir(exist_ok=True,parents=True);(root/p).write_text('x')
 assert available_skills(root)==['frameworks/nextjs','vulnerabilities/idor']

from tests.pg import temporary_database
from tests.test_artifacts import H,env,body
async def main():
 with tempfile.TemporaryDirectory() as td,tempfile.TemporaryDirectory() as sk,temporary_database() as dsn:
  (Path(sk)/'vulnerabilities').mkdir();(Path(sk)/'vulnerabilities/idor.md').write_text('x')
  with patch.dict(os.environ,env(td,dsn)|{'STRIX_SKILLS_ROOT':sk,'MAX_AGENT_TURNS':'300'},clear=True):
   from app.worker import create_app
   app=create_app()
   async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
    assert (await c.get('/strix/skills',headers=H)).json()==['vulnerabilities/idor']
    assert (await c.get('/status',headers=H)).json()['max_agent_turns']==300
    r=await c.post('/jobs',json=body('http://localhost/')|{'skills':['vulnerabilities/nope'],'max_turns':300},headers=H)
    assert r.status_code==422 and 'Unknown Strix skill' in r.text,r.text
    r=await c.post('/jobs',json=body('http://localhost/')|{'skills':['vulnerabilities/idor'],'max_turns':300,'instructions':'Focus on IDOR'},headers=H)
    assert r.status_code==202,r.text
asyncio.run(main())
src=(R/'app/worker.py').read_text()
assert '"--max-turns", "40"' not in src and 'build_strix_command(' in src
print('Passed: targets, instructions, skills and step limit reach the Strix command.')
ui=(R/'frontend/src/main.jsx').read_text()
assert 'function ActivityPanel' in ui and '<ActivityPanel' in ui and 'function TargetList' in ui and 'function SkillPicker' in ui
for key in ('targets:','instructions:','skills:','max_turns:'):assert key in ui,key
assert 'max={user.max_agent_turns??500}' in ui and "'/api/jobs/'+id+'/agent-map'" in ui and "'/api/jobs/'+id+'/events'" in ui
print("Passed: the form sends the new options and the details page shows the agents' activity.")
