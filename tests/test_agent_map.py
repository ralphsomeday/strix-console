"""Stage 2: per-assessment agent map and step count, stored at scan end. Fixture data only."""
import os,sys,json,sqlite3,pathlib,tempfile,asyncio
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from app.agent_map import build_agent_map

def make_run(root,extra_rows=0):
    run=root/'run';(run/'.state').mkdir(parents=True)
    (run/'.state'/'agents.json').write_text(json.dumps({'statuses':{'r':'completed','c':'failed'},'names':{'r':'Root agent','c':'Recon'},'parent_of':{'r':None,'c':'r'}}))
    db=sqlite3.connect(run/'.state'/'agents.db')
    db.execute('create table agent_messages (id integer primary key, session_id text, message_data text, created_at text)')
    call=lambda n,a:{'type':'function_call','name':n,'arguments':json.dumps(a)}
    rows=[('r',call('terminal_execute',{'command':'ls'})),('r',{'type':'function_call_output','output':'SECRET BODY'}),('r',call('browser_action',{'action':'goto','url':'https://a.example'})),
          ('r',{'type':'message','role':'assistant','content':[{'type':'output_text','text':'Planning next.'}]}),('r',call('python_action',{'code':'1+1'})),
          ('c',call('terminal_execute',{'command':'nmap a.example'})),('c',call('send_request',{'url':'https://a.example/api'}))]
    rows+=[('c',call('terminal_execute',{'command':'x'*190}))]*extra_rows
    for i,(sid,item) in enumerate(rows):db.execute('insert into agent_messages (session_id,message_data,created_at) values (?,?,?)',(sid,json.dumps(item),f'2026-12-12 19:{i//60%60:02d}:{i%60:02d}'))
    db.commit();db.close()
    (run/'vulnerabilities.json').write_text(json.dumps([{'severity':'high','agent_id':'c'}]))
    return run

with tempfile.TemporaryDirectory() as td:
    uid=os.getuid();m=build_agent_map(make_run(pathlib.Path(td)),expected_uid=uid)
    assert m['total_steps']==5,m['total_steps']   # tool calls only: 3 for root, 2 for the child
    a={x['id']:x for x in m['agents']}
    assert a['c']['parent']=='r' and a['r']['parent'] is None and a['c']['name']=='Recon' and a['c']['status']=='failed'
    assert m['severities']=={'critical':0,'high':1,'medium':0,'low':0,'info':0}
    assert a['r']['steps']==3 and a['c']['steps']==2 and a['c']['findings']==1 and a['r']['findings']==0
    texts=json.dumps(m,ensure_ascii=False);assert 'SECRET BODY' not in texts and 'terminal_execute · ls' in texts and 'Planning next.' in texts
    assert a['r']['first'].startswith('2026-12-12T19:00') and a['r']['last']>=a['r']['first']
    assert build_agent_map(pathlib.Path(td)/'run',expected_uid=uid+1) is None,'files owned by another user are refused'
with tempfile.TemporaryDirectory() as td:
    m=build_agent_map(make_run(pathlib.Path(td),extra_rows=20000),expected_uid=os.getuid(),cap_bytes=300_000)
    assert len(json.dumps(m))<=300_000 and m['total_steps']==20005
    c=[x for x in m['agents'] if x['id']=='c'][0];assert c['steps']==20002 and len(c['timeline'])<=200

from tests.pg import temporary_database
from tests.test_artifacts import H,env,body,wait
async def main():
 with tempfile.TemporaryDirectory() as td,temporary_database() as dsn:
  with patch.dict(os.environ,env(td,dsn),clear=True):
   from app.worker import create_app
   app=create_app()
   async with app.router.lifespan_context(app),httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
    j=(await c.post('/jobs',json=body('http://localhost/'),headers=H)).json()['id']
    d=await wait(c,j,{'completed'});assert d['total_steps']==2,d.get('total_steps')
    r=await c.get(f'/jobs/{j}/agent-map',headers=H);assert r.status_code==200 and r.json()['total_steps']==2,r.text
    assert (await c.get(f'/jobs/{j}/agent-map',headers=H|{'X-Operator':'two'})).status_code==200
    assert [x for x in (await c.get('/jobs',headers=H)).json() if x['id']==j][0]['total_steps']==2
    r=await c.get(f'/jobs/{j}/events',headers=H);assert r.status_code==200 and r.json()['version']==1 and r.json()['agents'][0]['name']=='Root agent',r.text
    assert (await c.get('/jobs/'+'0'*32+'/events',headers=H)).status_code==404
asyncio.run(main())
assert "'agent_map'" in (R/'app/migrations.py').read_text() and "'run_events'" in (R/'app/migrations.py').read_text()
print('Passed: agent map with per-agent steps, findings and capped timelines, stored per job.')
