"""0.14.12: the assessment report carries every finding the UI shows (status, note, where, when) plus the reproduction
steps kept with the run, in severity order with stable IDs, and a section that tells an AI agent how to fix them.
The same content downloads as Markdown for an agent and renders in the PDF."""
import os,sys,pathlib,asyncio,json,base64,time
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
from app.agent_report import compose
from app.report_pdf import render_pdf

JOB={'id':'a'*32,'target':'https://shop.test/','targets':['https://shop.test/'],'status':'completed','created':1797000000,'ended':1797003600,
     'mode':'standard','configured_model':'model-x','budget_usd':50,'usage':{'cost_usd':12.5},'total_steps':300,'goal':'Find IDORs',
     'skills':['idor','xss','authentication_jwt'],'instructions':'Sign in as both buyers.'}
TRACKED=[{'id':'c2','strix_id':'v2','title':'Reflected XSS','severity':'medium','status':'accepted','status_note':'Behind WAF','status_by':'Alex',
          'application':'Shop','environment':'Production','endpoint':'/search','method':'GET','cwe':'CWE-79','first_seen':1796000000,'times_seen':3,
          'details':{'description':'q is echoed','impact':'Session theft','remediation_steps':'Encode output','cvss':6.1}},
         {'id':'c1','strix_id':'v1','title':'IDOR on orders','severity':'high','status':'open','status_note':'','status_by':None,
          'application':'Shop','environment':'Production','endpoint':'/api/orders/42','method':'GET','cwe':'CWE-639','first_seen':1797000000,'times_seen':1,
          'details':{'description':'Order 42 readable by another buyer','impact':'Data leak','remediation_steps':'Check ownership','cvss':8.1,'confidence':'high'}}]
DETAILS=[{'id':'v1','title':'IDOR on orders','severity':'high','technical_analysis':'No ownership check','poc_description':'Sign in as buyer B, request order 42',
          'poc_script_code':'curl -s https://shop.test/api/orders/42\n# a fence inside: ```\necho done','fix_verification':'Returns 404 for buyer B',
          'code_locations':['api/orders.py:10-14'],'evidence':'HTTP/1.1 200 OK'}]

md=compose(JOB,TRACKED,DETAILS,'# Security Penetration Test Report\n\nThe agent found two issues.\n',include_meta=True)
assert 'contains working exploit details' in md,'a warning that the report holds exploit details'
assert '## For an AI agent fixing these findings' in md
assert md.index('### F-1 · High · IDOR on orders')<md.index('### F-2 · Medium · Reflected XSS'),'most severe first, stable IDs'
assert '| F-1 | High | IDOR on orders |' in md and '| F-2 | Medium | Reflected XSS |' in md,'a summary table with one row per finding'
for s in ['Accepted risk','Behind WAF','Alex','Shop · Production','GET /api/orders/42','CWE-639','CVSS 8.1','Seen in 3 assessments',
          'Order 42 readable by another buyer','Check ownership','#### How to reproduce','Sign in as buyer B, request order 42',
          'No ownership check','#### How to verify the fix','Returns 404 for buyer B','api/orders.py:10-14','HTTP/1.1 200 OK','Console finding c1']:
    assert s in md,s
fence=md[md.index('curl -s'):]; assert '````' in md[:md.index('curl -s')][-20:] or '````\n' in md,'a code fence longer than any inside the PoC'
assert md.count('Reproduction steps were not captured')==1,'F-2 has no detail: said once, plainly'
assert '- idor\n- xss\n- authentication_jwt' in md,'skills as a clean list'
assert md.index('## Appendix: the agent')>md.index('### F-2'),'the Strix narrative comes last'
assert '\n## Security Penetration Test Report' not in md and '### Security Penetration Test Report' in md,'its headings sit under the appendix'
assert '| Cost | $12.50 of $50.00 budget |' in md
only=compose(JOB,[],DETAILS,'',include_meta=False)
assert '### F-1 · High · IDOR on orders' in only and 'Sign in as buyer B' in only,'a run not tracked by the Console still lists what Strix found'
assert '| Cost |' not in only,'the PDF has its own cover table'
none=compose(JOB,[],None,'',include_meta=True)
assert 'No findings were reported' in none

pdf=render_pdf(compose(JOB,TRACKED,DETAILS+[{'id':'v2','poc_script_code':'x'*400}],'# R\n',include_meta=False),JOB)
assert pdf[:4]==b'%PDF' and len(pdf)>4000
from app.report_pdf import _cover_html
cover=_cover_html(JOB)
assert '<li>idor</li>' in cover and 'Strix skills' in cover and 'idor, xss' not in cover,'skills are a list on the cover, not a justified line'

W=(R/'app'/'web.py').read_text();S=(R/'frontend'/'src'/'main.jsx').read_text()
assert '"/api/jobs/{job_id}/report-agent.md"' in W and '/findings-detail' in W
assert 'Report for an AI agent (.md)' in S and "downloadReport(job,'agent')" in S

async def endpoint():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'shop.test','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.common import database
   from app.web import create_app
   app=create_app();now=time.time();J='a'*32
   with database() as c:
    c.execute('INSERT INTO sessions VALUES (?,?,?,?)',('one','one','csrf-one',now+900))
    c.execute("INSERT INTO operator_profiles VALUES ('one','Alex') ON CONFLICT DO NOTHING")
    c.execute("INSERT INTO workspaces (id,name,description,hosts,created) VALUES ('b','Project B','','[]'::jsonb,1)")
    c.execute("INSERT INTO applications (id,name,created_by,created,updated,workspace_id) VALUES ('a1','Shop','one',0,0,'default')")
    c.execute("INSERT INTO environments (id,application_id,name,targets,created,updated) VALUES ('e1','a1','Production','[\"https://shop.test/\"]'::jsonb,0,0)")
    def f(i,ws,sev,status,strix,note=''):
     c.execute("INSERT INTO findings (id,workspace_id,application_id,environment_id,scope_key,match_key,title,severity,status,status_note,status_by,first_seen,last_seen,endpoint,method,details) VALUES (?,?,'a1','e1','env:e1',?,?,?,?,?,'one',?,?,'/x','GET',?::jsonb)",(i,ws,'k'+i,'T'+i,sev,status,note,now,now,json.dumps({'id':strix,'description':'D'+i})))
     c.execute("INSERT INTO finding_occurrences VALUES (?,?,?,?::jsonb,?)",(i,J,sev,json.dumps({'id':strix}),now))
     c.execute("INSERT INTO findings_ingested (job_id,ingested) VALUES (?,?) ON CONFLICT DO NOTHING",(J,now))
    f('c1','default','high','open','v1');f('c2','default','low','false_positive','v2','Not reachable');f('x9','b','critical','open','v9')
   cookie=TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':'one'}).encode())).decode()
   async def remote(req):
    p=req.url.path
    if p=='/jobs/'+J:return httpx.Response(200,json=JOB|{'workspace_id':'default'})
    if p=='/jobs/'+J+'/report':return httpx.Response(200,text='# Security Penetration Test Report\n')
    if p=='/jobs/'+J+'/findings-detail':return httpx.Response(200,json={'findings':DETAILS})
    if p=='/findings-artifacts':return httpx.Response(200,json=[])
    return httpx.Response(200,json={'ready':False,'fixture':False})
   real=httpx.AsyncClient
   def mock(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
   import app.web as web
   with patch.object(web.httpx,'AsyncClient',mock):
    async with real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c:
     c.cookies.set('strix_session',cookie)
     r=await c.get('/api/jobs/'+J+'/report-agent.md',headers={'X-Workspace':'default'});assert r.status_code==200,r.text
     assert r.headers['content-type'].startswith('text/markdown') and 'for-agents' in r.headers['content-disposition']
     t=r.text
     assert '### F-1 · High · Tc1' in t and 'Sign in as buyer B' in t and 'Dc1' in t,'tracked finding with its reproduction steps'
     assert '### F-2 · Low · Tc2' in t and 'False positive' in t and 'Not reachable' in t and 'Alex' in t
     assert 'Tx9' not in t,'another workspace never leaks in'
     r=await c.get('/api/jobs/'+J+'/report.pdf',headers={'X-Workspace':'default'});assert r.status_code==200 and r.content[:4]==b'%PDF'
asyncio.run(endpoint())
print('Passed: the agent-ready report lists every finding with status, where, when and reproduction steps, as Markdown and PDF.')
