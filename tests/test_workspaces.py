"""0.13: several workspaces; each tab picks one with X-Workspace; the last choice is remembered per operator."""
import os,sys,pathlib,asyncio,json,base64,time
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
async def main():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.common import database
   from app.web import create_app
   app=create_app()
   JOBS={};DOWN=[False]  # the Worker has its own database: its job counts come over its API
   with database() as c:
    for i in ['one','two']:c.execute('INSERT INTO sessions VALUES (?,?,?,?)',(i,i,'csrf-'+i,time.time()+900))
   def cookie(i):return TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':i}).encode())).decode()
   real=httpx.AsyncClient
   async def remote(req):
    if req.url.host=='worker.internal' and req.url.path=='/jobs/count':return httpx.Response(503) if DOWN[0] else httpx.Response(200,json={'n':JOBS.get(req.url.params['workspace'],0)})
    if req.url.host=='worker.internal':return httpx.Response(200,json={'ready':False,'fixture':False,'allowed_hosts':['localhost'],'max_budget_usd':1,'max_scan_minutes':240,'max_agent_turns':500})
    return httpx.Response(200,json={})
   def mock(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
   import app.web as web
   with patch.object(web.httpx,'AsyncClient',mock):
    async with real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c, real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as other:
     c.cookies.set('strix_session',cookie('one'));other.cookies.set('strix_session',cookie('two'))
     h={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-one'}
     assert (await c.post('/api/workspaces',json={'name':'Project B'})).status_code==403,'CSRF required'
     r=await c.post('/api/workspaces',headers=h,json={'name':'Project B','description':'Second app'});assert r.status_code==200,r.text;w=r.json()
     assert w['hosts']==[] and w['name']=='Project B' and w['description']=='Second app'
     assert (await c.post('/api/workspaces',headers=h,json={'name':'Project B'})).status_code==409
     assert (await c.post('/api/workspaces',headers=h,json={'name':'Bad\x07'})).status_code==422
     assert (await c.get('/api/settings',headers={'X-Workspace':w['id']})).json()['allowed_hosts']==[]
     s=(await c.get('/api/settings')).json();assert s['allowed_hosts']==['localhost'] and s['workspace_name']=='Security workspace',s
     r=await c.put('/api/settings/workspace',headers=h|{'X-Workspace':w['id']},json={'name':'Project B','allowed_hosts':['b.localhost']});assert r.status_code==200,r.text
     assert (await c.get('/api/settings',headers={'X-Workspace':w['id']})).json()['allowed_hosts']==['b.localhost']
     assert (await c.get('/api/settings')).json()['allowed_hosts']==['localhost'],'other workspace untouched'
     r=await c.put(f"/api/workspaces/{w['id']}",headers=h,json={'name':'Project Bee','description':'','allowed_hosts':['b.localhost','B.localhost']});assert r.status_code==200 and r.json()['hosts']==['b.localhost'],r.text
     assert (await c.put(f"/api/workspaces/{w['id']}",headers=h,json={'name':'Security workspace','description':'','allowed_hosts':[]})).status_code==409
     assert (await c.put('/api/workspaces/current',headers=h,json={'id':'nope'})).status_code==404
     assert (await c.put('/api/workspaces/current',headers=h,json={'id':w['id']})).status_code==200
     assert (await c.get('/api/me')).json()['workspace']=={'id':w['id'],'name':'Project Bee','logo':None},'remembered per operator'
     assert (await other.get('/api/me')).json()['workspace']['id']=='default','not for the other operator'
     assert (await c.get('/api/me',headers={'X-Workspace':'nope'})).json()['workspace']['id']==w['id'],'stale header falls back'
     assert (await c.get('/api/me',headers={'X-Workspace':'default'})).json()['workspace']['id']=='default','header wins'
     lst=(await other.get('/api/workspaces')).json()
     assert {x['name'] for x in lst['workspaces']}=={'Security workspace','Project Bee'} and lst['current']=='default'
     b=[x for x in lst['workspaces'] if x['id']==w['id']][0];assert (b['applications'],b['personas'],b['assessments'])==(0,0,0)
     JOBS[w['id']]=1
     r=await c.delete(f"/api/workspaces/{w['id']}",headers=h);assert r.status_code==409 and 'first' in r.text,r.text
     JOBS.clear();DOWN[0]=True
     assert (await c.delete(f"/api/workspaces/{w['id']}",headers=h)).status_code==503,'not deleted when the Worker cannot confirm it has no assessments'
     assert [x['assessments'] for x in (await c.get('/api/workspaces')).json()['workspaces'] if x['id']==w['id']]==[None],'unknown, not 0'
     DOWN[0]=False
     assert (await c.delete(f"/api/workspaces/{w['id']}",headers=h)).status_code==200
     assert (await c.get('/api/me')).json()['workspace']['id']=='default','deleted workspace falls back'
     r=await c.delete('/api/workspaces/default',headers=h);assert r.status_code==409 and 'at least one' in r.text,r.text
 print('Passed: workspaces are created, edited, chosen per tab, remembered per operator, and deleted only when empty.')
asyncio.run(main())
