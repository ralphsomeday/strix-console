"""Shared world for the 0.15.0 schedule tests: a Console with two signed-in operators (one = Alex, two = Sam), an
application Shop with environment Dev (two targets, one persona), plans Deep / Quick / Repo, and a Worker mock whose
jobs the test can steer (status per job, a failing POST)."""
import os,sys,pathlib,json,base64,time,contextlib
from types import SimpleNamespace
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
CFG={'goal':'full','mode':'quick','budget_usd':.5,'timeout_minutes':30,'max_turns':300,'skills':[],'instructions':'Go'}
BASE='http://localhost:8787'

@contextlib.asynccontextmanager
async def world(**extra):
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':BASE,'OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client',
       'OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,
       'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost,admin.localhost,b.localhost',
       'MAX_SCAN_BUDGET_USD':'10','SCHEDULES_DISABLED':'1'}|extra
  with patch.dict(os.environ,env,clear=True):
   from app.common import database
   from app.web import create_app, record_sign_in
   app=create_app()
   from app.migrations import apply,WORKER_MIGRATIONS
   W=SimpleNamespace(app=app,db=database,jobs={},sent=[],fail_post=None,calls=[],provider=None,
                     requests={},lose=None,old_worker=False,cancelled=[],progress={},slack_posts=[],slack_fail=None,linear_calls=[],linear_fail=None,linear_admin=True,artifacts=[],details={},events={},maps={})
   with database() as c:
    apply(c,'worker',WORKER_MIGRATIONS)
    for sid,name in (('one','Alex'),('two','Sam')):
     c.execute('INSERT INTO sessions VALUES (?,?,?,?)',(sid,sid,'csrf-'+sid,time.time()+3600))
     record_sign_in(c,sid,name)
   def linear(req):
    q=json.loads(req.content);v=q.get('variables') or {};text=q['query']
    op=next(o for o in ('issueCreate','commentCreate','issueUpdate','webhookCreate','webhookDelete','team(','teams') if o in text).rstrip('(')
    W.linear_calls.append((op,v,req.headers.get('authorization')))
    if W.linear_fail:return httpx.Response(W.linear_fail,json={'errors':[{'message':'x','extensions':{'code':'AUTHENTICATION_ERROR' if W.linear_fail==401 else 'X'}}]})
    if op=='teams':return httpx.Response(200,json={'data':{'teams':{'nodes':[{'id':'team-1','key':'ENG','name':'Engineering'}]}}})
    if op=='team':return httpx.Response(200,json={'data':{'team':{'states':{'nodes':[{'id':'st-todo','type':'unstarted','position':1},{'id':'st-prog','type':'started','position':2},
        {'id':'st-done','type':'completed','position':3},{'id':'st-cancel','type':'canceled','position':4}]},'labels':{'nodes':[{'id':'lab-1','name':'security'}]}}}})
    if op=='webhookCreate':
     if not W.linear_admin:return httpx.Response(200,json={'errors':[{'message':'Forbidden: admin required','extensions':{'code':'FORBIDDEN'}}]})
     return httpx.Response(200,json={'data':{'webhookCreate':{'success':True,'webhook':{'id':'wh-1'}}}})
    if op=='issueCreate':
     n=sum(c[0]=='issueCreate' for c in W.linear_calls)
     return httpx.Response(200,json={'data':{'issueCreate':{'success':True,'issue':{'id':f'iss-{n}','identifier':f'ENG-{400+n}','url':f'https://linear.app/acme/issue/ENG-{400+n}','state':{'type':'unstarted'}}}}})
    return httpx.Response(200,json={'data':{op:{'success':True}}})
   async def remote(req):
    if req.url.host=='api.linear.app':return linear(req)
    if req.url.host=='hooks.slack.com':
     W.slack_posts.append(json.loads(req.content))
     return httpx.Response(W.slack_fail or 200,text='no_service' if W.slack_fail==404 else 'ok')
    if req.url.host!='worker.internal':
     if W.provider=='down':raise httpx.ConnectError('down',request=req)
     return httpx.Response(W.provider or 200,json={'error':{'code':'rate_limit_exceeded'}} if W.provider else {'ok':True})
    W.calls.append((req.method,req.url.path,req.headers.get('x-operator')))
    if req.method=='POST' and req.url.path=='/jobs':
     if W.fail_post:return httpx.Response(W.fail_post,json={'detail':'Scanning is paused'})
     rid=json.loads(req.content).get('request_id')
     if W.lose=='before':raise httpx.ReadTimeout('lost',request=req)  # it never arrived
     if W.old_worker:rid=None  # before 0.24.0 the Worker ignored it
     if rid in W.requests:return httpx.Response(202,json={'id':W.requests[rid],'status':'queued'})
     jid=f'{len(W.sent)+1:032x}';W.sent.append(json.loads(req.content)|{'operator':req.headers.get('x-operator')})
     W.jobs[jid]={'id':jid,'status':'queued','created':time.time(),'ended':None,'workspace_id':req.headers.get('x-workspace'),'owner':req.headers.get('x-operator')}
     if rid:W.requests[rid]=jid
     if W.lose=='after':raise httpx.ReadTimeout('lost',request=req)  # queued, but the answer got lost
     return httpx.Response(202,json={'id':jid,'status':'queued'})
    parts=req.url.path.strip('/').split('/')
    if parts[0]=='jobs' and len(parts)==2 and parts[1] in W.jobs:return httpx.Response(200,json=W.jobs[parts[1]])
    if parts[0]=='jobs' and len(parts)==2 and len(parts[1])==32:return httpx.Response(404,json={'detail':'Job not found'})
    if parts[0]=='jobs' and len(parts)==1:return httpx.Response(200,json=list(W.jobs.values()))
    if req.url.path=='/jobs/summary':
     ids=req.url.params.get('ids','').split(',');asked={W.requests[r]:r for r in req.url.params.get('request_ids','').split(',') if r in W.requests}
     return httpx.Response(200,json=[W.jobs[i]|{'request_id':asked.get(i)} for i in dict.fromkeys([*ids,*asked]) if i in W.jobs])
    if req.url.path=='/jobs/count':return httpx.Response(200,json={'n':sum(j.get('workspace_id')==req.url.params.get('workspace') for j in W.jobs.values())})
    if req.url.path=='/strix/skills':return httpx.Response(200,json=['vulnerabilities/idor','vulnerabilities/xss'])
    if parts[0]=='jobs' and len(parts)==3 and parts[2]=='cancel':
     W.cancelled.append(parts[1]);W.jobs[parts[1]]|={'status':'cancelled','ended':time.time()};return httpx.Response(200,json=W.jobs[parts[1]])
    if parts[0]=='jobs' and len(parts)==3 and parts[2]=='progress':return httpx.Response(200,json=W.progress.get(parts[1],{}))
    if req.url.path=='/findings-artifacts':
     after=float(req.url.params.get('after') or 0);return httpx.Response(200,json=[a for a in W.artifacts if a['created']>after])
    if parts[0]=='jobs' and len(parts)==3 and parts[2]=='findings-detail':return httpx.Response(200,json={'findings':W.details.get(parts[1])})
    if parts[0]=='jobs' and len(parts)==3 and parts[2] in ('events','agent-map'):
     store=W.events if parts[2]=='events' else W.maps
     return httpx.Response(200,json=store[parts[1]]) if parts[1] in store else httpx.Response(404,json={'detail':'Nothing recorded'})
    if parts[0]=='jobs' and len(parts)==3 and parts[2]=='report':return httpx.Response(200,text='')
    return httpx.Response(200,json=({} if W.old_worker else {'request_ids':True})|{'ready':False,'fixture':False,'allowed_hosts':['localhost'],'max_budget_usd':10,'max_scan_minutes':240,'max_agent_turns':500})
   real=httpx.AsyncClient
   def mock(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
   import app.web as web
   sign=lambda sid:TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':sid}).encode())).decode()
   with patch.object(web.httpx,'AsyncClient',mock):
    async with real(transport=httpx.ASGITransport(app=app),base_url=BASE,headers={'Origin':BASE,'X-CSRF-Token':'csrf-one'}) as one, \
               real(transport=httpx.ASGITransport(app=app),base_url=BASE,headers={'Origin':BASE,'X-CSRF-Token':'csrf-two'}) as two, \
               real(transport=httpx.ASGITransport(app=app),base_url=BASE) as anon:
     one.cookies.set('strix_session',sign('one'));two.cookies.set('strix_session',sign('two'))
     W.one,W.two,W.anon=one,two,anon
     for cl in (one,two):
      r=await cl.post('/api/settings/llm/connections',json={'name':'Mine','provider':'openai','model':'m1','api_key':'k'*24});assert r.status_code==200,r.text
     W.deep=(await one.post('/api/plans',json={'name':'Deep','run_config':CFG|{'budget_usd':5}})).json()['id']
     W.quick=(await one.post('/api/plans',json={'name':'Quick','run_config':CFG})).json()['id']
     W.repo=(await one.post('/api/plans',json={'name':'Repo','run_config':CFG|{'repository':'https://github.com/acme/shop'}})).json()['id']
     W.app_id=(await one.post('/api/applications',json={'name':'Shop'})).json()['id']
     r=await one.post(f'/api/applications/{W.app_id}/environments',json={'name':'Dev','targets':['http://localhost/','http://admin.localhost/']});W.env=r.json()['id']
     W.env2=(await one.post(f'/api/applications/{W.app_id}/environments',json={'name':'Staging','targets':['http://b.localhost/']})).json()['id']
     P={'name':'customer-a','role':'Customer','avatar':'teal','username':'a@example.test','login_method':'password','password':'Pass-12345'}
     W.persona=(await one.post(f'/api/environments/{W.env}/personas',json=P|{'login_target':'http://localhost/','login_path':'/login'})).json()['id']
     W.persona2=(await one.post(f'/api/environments/{W.env2}/personas',json=P|{'login_target':'http://b.localhost/','login_path':'/login'})).json()['id']
     W.B=(await one.post('/api/workspaces',json={'name':'Project B'})).json()['id']
     W.other_plan=(await one.post('/api/plans',headers={'X-Workspace':W.B},json={'name':'Deep','run_config':CFG})).json()['id']
     W.rule=lambda **kw:{'name':'Weekly Dev','plan_id':W.quick,'targets':['http://localhost/'],'persona_ids':[W.persona],
                         'cadence':'weekly','days':[0],'time_of_day':'07:00','timezone':'Europe/Amsterdam'}|kw
     yield W
