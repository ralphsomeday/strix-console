"""0.14: findings tracked across runs. The same issue found again counts once; open, fixed, accepted and false-positive
states; Reopened when a fixed one comes back; Not found in last run only after a completed run of the same environment."""
import os,sys,pathlib,asyncio,json,base64,time
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
from app.findings import normalise_path, match_key, scope_key
assert normalise_path('/API/orders/42/items/9f1c2b3a4d5e6f70?x=1')=='/api/orders/{id}/items/{id}'
assert normalise_path('https://shop.test/a/3f2504e0-4f89-11d3-9a0c-0305e82c3301/#x')=='/a/{id}'
assert match_key({'endpoint':'/api/orders/1','method':'get','cwe':'CWE-639'})==match_key({'endpoint':'/api/orders/77/','method':'GET','cwe':'CWE-639'})
assert match_key({'title':'Reflected XSS in search box 2'})==match_key({'title':'Reflected  XSS, in search box!'})=='t:reflected xss in search box'
assert scope_key('e1','https://a.test/')=='env:e1' and scope_key(None,'https://A.test:8443/x')=='host:a.test'
IDOR=lambda p:{'title':'IDOR on orders','severity':'high','endpoint':p,'method':'GET','cwe':'CWE-639'}
XSS={'title':'Reflected XSS in search box 2','severity':'medium'}
async def main():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'shop.test','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.common import database
   from app.web import create_app
   app=create_app()
   ARTIFACTS=[]  # the Worker's findings artifacts; it has its own database and serves them over its API
   with database() as c:
    c.execute('INSERT INTO sessions VALUES (?,?,?,?)',('one','one','csrf-one',time.time()+900))
    c.execute("INSERT INTO workspaces (id,name,description,hosts,created) VALUES ('b','Project B','','[]'::jsonb,1)")
    c.execute("INSERT INTO applications (id,name,created_by,created,updated,workspace_id) VALUES ('a1','Shop','one',0,0,'default')")
    c.execute("INSERT INTO environments (id,application_id,name,targets,created,updated) VALUES ('e1','a1','Dev','[\"https://shop.test/\"]'::jsonb,0,0)")
   seq=[0]
   def run(found,status='completed'):
    seq[0]+=1;j=f'{seq[0]:032x}';now=1000+seq[0]
    with database() as c:
     c.execute("INSERT INTO job_environments (job_id,environment_id,started_by,created) VALUES (?,'e1','one',?)",(j,now))
    ARTIFACTS.append({'job_id':j,'created':float(now),'content':{'job':{'id':j,'status':status,'ended':now,'workspace_id':'default','targets':['https://shop.test/']},'findings':found}})
    return j
   cookie=TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':'one'}).encode())).decode()
   async def remote(req):
    if req.url.path=='/findings-artifacts':
     q=req.url.params;after=(float(q['after']),q['after_id']);limit=int(q['limit'])
     return httpx.Response(200,json=sorted([a for a in ARTIFACTS if (a['created'],a['job_id'])>after],key=lambda a:(a['created'],a['job_id']))[:limit])
    return httpx.Response(200,json={'ready':False,'fixture':False})
   real=httpx.AsyncClient
   def mock(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
   import app.web as web
   with patch.object(web.httpx,'AsyncClient',mock):
    async with real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c:
     c.cookies.set('strix_session',cookie)
     W={'X-CSRF-Token':'csrf-one','X-Workspace':'default','Origin':'http://localhost:8787'}
     async def lst(**q):r=await c.get('/api/findings',params=q,headers={'X-Workspace':'default'});assert r.status_code==200 and isinstance(r.json(),list),r.text[:300];return {f['title']:f for f in r.json()}
     run([IDOR('/api/orders/1'),XSS])
     first=await lst();assert set(first)=={'IDOR on orders','Reflected XSS in search box 2'} and all(f['status']=='open' for f in first.values()),first
     assert first['IDOR on orders']['application']=='Shop' and first['IDOR on orders']['environment']=='Dev' and list(first)[0]=='IDOR on orders','high before medium'
     run([IDOR('/api/orders/77')])
     f=await lst();assert len(f)==2 and f['IDOR on orders']['occurrences']==2 and f['Reflected XSS in search box 2']['not_found'] is True and f['IDOR on orders']['not_found'] is False,f
     idor=f['IDOR on orders']['id']
     r=await c.put(f'/api/findings/{idor}/status',json={'status':'fixed','note':'Patched in 1.2'},headers=W);assert r.status_code==200,r.text
     assert (await c.put(f'/api/findings/{idor}/status',json={'status':'bogus'},headers=W)).status_code==422
     assert (await c.put(f'/api/findings/{idor}/status',json={'status':'fixed','note':'x'*1001},headers=W)).status_code==422
     assert (await c.put(f'/api/findings/{idor}/status',json={'status':'fixed'},headers={'X-Workspace':'default','Origin':'http://localhost:8787'})).status_code==403,'CSRF'
     run([IDOR('/api/orders/5')])
     f=await lst();assert f['IDOR on orders']['status']=='open' and f['IDOR on orders']['reopened'] is True,f['IDOR on orders']
     run([IDOR('/api/orders/6')],status='cancelled')
     f=await lst();assert f['Reflected XSS in search box 2']['not_found'] is True,'unchanged by a stopped run'
     xss=f['Reflected XSS in search box 2']['id'];before=f['Reflected XSS in search box 2']['occurrences']
     assert (await c.put(f'/api/findings/{xss}/status',json={'status':'accepted','note':'Internal tool'},headers=W)).status_code==200
     run([XSS])
     f=await lst();assert f['Reflected XSS in search box 2']['status']=='accepted' and f['Reflected XSS in search box 2']['occurrences']==before+1 and f['Reflected XSS in search box 2']['not_found'] is False,f
     d=(await c.get(f'/api/findings/{xss}',headers={'X-Workspace':'default'})).json()
     assert d['status_note']=='Internal tool' and d['status_by'] and d['details']['title'].startswith('Reflected') and len(d['occurrences'])==before+1 and {'job_id','severity','seen'}<=set(d['occurrences'][0]),d
     assert set(await lst(status='accepted'))=={'Reflected XSS in search box 2'} and set(await lst(severity='high'))=={'IDOR on orders'}
     assert set(await lst(environment='e1'))==set(f) and set(await lst(application='a1'))==set(f)
     run([IDOR('/api/orders/8'),XSS]);run([IDOR('/api/orders/9')])
     await asyncio.gather(c.get('/api/findings',headers={'X-Workspace':'default'}),c.get('/api/findings',headers={'X-Workspace':'default'}))
     with database() as db:
      assert db.execute('SELECT count(*) AS n FROM findings').fetchone()['n']==2
      assert db.execute('SELECT count(*) AS n FROM findings_ingested').fetchone()['n']==seq[0]
     assert (await c.get('/api/findings',headers={'X-Workspace':'b'})).json()==[],'another workspace sees none'
     assert (await c.get(f'/api/findings/{xss}',headers={'X-Workspace':'b'})).status_code==404
     assert (await c.put(f'/api/findings/{xss}/status',json={'status':'open'},headers={'X-CSRF-Token':'csrf-one','X-Workspace':'b','Origin':'http://localhost:8787'})).status_code==404
asyncio.run(main())
print('Passed: findings are tracked across runs with open, fixed, accepted and false-positive states, per workspace.')
