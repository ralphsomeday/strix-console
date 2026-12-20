"""Live scan progress: read Strix's run folder (.state/agents.json, .state/agents.db, vulnerabilities.json)
without touching the target. Fixture data only."""
import os,sys,json,sqlite3,pathlib,tempfile,asyncio
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from app.progress import scan_progress,run_name_from_log

def make_run(root):
    run=root/'strix_runs'/'app-example-com_50fd';(run/'.state').mkdir(parents=True)
    (run/'.state'/'agents.json').write_text(json.dumps({'statuses':{'a1':'running','a2':'completed'},'names':{'a1':'Root agent','a2':'Recon'}}))
    db=sqlite3.connect(run/'.state'/'agents.db')
    db.execute('create table agent_messages (id integer primary key, session_id text, message_data text, created_at text)')
    rows=[('a2',{'type':'function_call','name':'terminal_execute','arguments':json.dumps({'command':'nmap -sV   app.example.com'})},'2026-12-12 19:00:01'),
          ('a2',{'type':'function_call_output','call_id':'x','output':'SECRET RESPONSE BODY'},'2026-12-12 19:00:02'),
          ('a1',{'type':'message','role':'assistant','content':[{'type':'output_text','text':'Login form found; testing for SQL injection next.'}]},'2026-12-12 19:00:03'),
          ('a1',{'type':'message','role':'user','content':'internal task text'},'2026-12-12 19:00:04'),
          ('a1',{'type':'function_call','name':'browser_action','arguments':json.dumps({'action':'goto','url':'https://app.example.com/login'+'x'*400})},'2026-12-12 19:00:05')]
    for sid,item,at in rows: db.execute('insert into agent_messages (session_id,message_data,created_at) values (?,?,?)',(sid,json.dumps(item),at))
    db.commit();db.close()
    (run/'vulnerabilities.json').write_text(json.dumps([{'severity':'High'},{'severity':'info'},{'severity':'critical'}]))
    return run

with tempfile.TemporaryDirectory() as td:
    run=make_run(pathlib.Path(td));uid=os.getuid()
    p=scan_progress(run,expected_uid=uid)
    assert p['agents']==[{'name':'Root agent','status':'running','steps':1},{'name':'Recon','status':'completed','steps':1}],p['agents']  # steps: tool calls so far, per agent (0.13.3)
    assert p['findings']=={'critical':1,'high':1,'medium':0,'low':0,'info':1},p['findings']
    texts=[s['text'] for s in p['steps']]
    assert texts[0]=='terminal_execute · nmap -sV app.example.com',texts
    assert p['steps'][0]['agent']=='Recon' and p['steps'][0]['kind']=='tool'
    assert texts[1]=='Login form found; testing for SQL injection next.' and p['steps'][1]['kind']=='note'
    assert texts[2].startswith('browser_action · goto https://app.example.com/login') and len(texts[2])<=200,texts[2]
    assert not any('SECRET' in t or 'internal task' in t for t in texts),'tool output and internal prompts stay out'
    assert p['steps'][0]['at']=='2026-12-12T19:00:01+00:00'
    assert p['last_activity'] and p['last_activity']>0
    assert len(scan_progress(run,expected_uid=uid,limit=2)['steps'])==2
    assert scan_progress(run,expected_uid=uid+1)['steps']==[],'files owned by another user are not read'
    # a symlinked database is refused
    real=run/'.state'/'agents.db';moved=pathlib.Path(td)/'elsewhere.db';real.rename(moved);real.symlink_to(moved)
    assert scan_progress(run,expected_uid=uid)['steps']==[]
    assert scan_progress(pathlib.Path(td)/'missing',expected_uid=uid)=={'agents':[],'findings':{'critical':0,'high':0,'medium':0,'low':0,'info':0},'found':[],'steps':[],'last_activity':None,'usage':None}

banner='╭─ STRIX ──╮\n│  Target  https://app.example.com │\n│  Output  strix_runs/app-example-com_50fd  │\n'.encode()
assert run_name_from_log(banner)=='app-example-com_50fd'
assert run_name_from_log(b'Output  strix_runs/../etc')is None and run_name_from_log(b'nothing') is None

# Worker endpoint: auth, owner scoping, queued phase
from tests.pg import temporary_database
from tests.test_artifacts import H,env,body
async def endpoint():
    with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ,env(td,dsn),clear=True):
        from app.worker import create_app
        app=create_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
            j=(await c.post('/jobs',json=body('http://localhost/'),headers=H)).json()['id']
            d=(await c.get(f'/jobs/{j}/progress',headers=H)).json()
            assert d['live'] is True and d['phase']=='queued' and d['steps']==[] and 'now' in d,d
            assert (await c.get(f'/jobs/{j}/progress',headers=H|{'X-Operator':'other'})).status_code==200
            assert (await c.get(f'/jobs/{j}/progress')).status_code==401
asyncio.run(endpoint())
web=(R/'app/web.py').read_text()
assert '"/api/jobs/{job_id}/progress"' in web,'Console must proxy progress'
print('Passed: progress reads agents, steps and findings safely; Worker and Console expose it.')
