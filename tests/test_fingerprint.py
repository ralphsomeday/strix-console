"""Stage 2c: one plain request per target picks the skills; goals and a Customize section keep the form short."""
import os,sys,pathlib,asyncio,json,base64,time,tempfile
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from app.fingerprint import detect,fingerprint,MAX_BYTES

def names(found):return {t['name'] for t in found}
def skills(found):return {s for t in found for s in t['skills']}
nxt=detect({'x-powered-by':'Next.js'},'<script id="__NEXT_DATA__">{}</script><script src="https://abc.supabase.co/x"></script>')
assert {'Next.js','Supabase'}<=names(nxt) and {'frameworks/nextjs','technologies/supabase'}<=skills(nxt),nxt
login=detect({},'<form><input type="email"><input type="password" name="password"></form>')
assert 'vulnerabilities/authentication_jwt' in skills(login),login
assert detect({'server':'nginx'},'<html><body>Hello</body></html>')==[]
assert 'protocols/graphql' in skills(detect({},'fetch("/graphql",{method:"POST"})'))
assert 'technologies/firebase' in skills(detect({},'<script src="/__/firebase/init.js"></script>'))
assert 'frameworks/django' in skills(detect({'set-cookie':'csrftoken=abc; Path=/'},''))

real=httpx.AsyncClient
def routed(handler):
 def make(*a,**kw):kw['transport']=httpx.MockTransport(handler);return real(*a,**kw)
 return make

async def unit():
 seen=[]
 async def site(req):
  seen.append(req.url.host)
  if req.url.host=='app.example' and req.url.path=='/':return httpx.Response(302,headers={'location':'https://evil.example/'})
  if req.url.host=='big.example':return httpx.Response(200,text='<p>'+'a'*(MAX_BYTES*2)+'</p>__NEXT_DATA__')
  if req.url.host=='ok.example':return httpx.Response(200,headers={'x-powered-by':'Next.js'},text='<html></html>')
  return httpx.Response(200,text='<html>evil __NEXT_DATA__</html>')
 with patch('httpx.AsyncClient',routed(site)):
  r=await fingerprint('https://app.example/',['app.example'])
  assert 'evil.example' not in seen and r['skills']==[] and 'allowlist' in r['note'],(seen,r)
  r=await fingerprint('https://big.example/',['big.example'])
  assert r['reachable'] and 'frameworks/nextjs' not in r['skills'],'the body is cut at MAX_BYTES'
  r=await fingerprint('https://ok.example/',['ok.example'])
  assert r['reachable'] and r['skills']==['frameworks/nextjs'] and r['technologies']==['Next.js'],r
  r=await fingerprint('https://nope.example/',['ok.example'])
  assert not r['reachable'] and 'nope.example' not in seen
 async def down(req):raise httpx.ConnectError('refused')
 with patch('httpx.AsyncClient',routed(down)):
  r=await fingerprint('https://ok.example/',['ok.example'])
  assert not r['reachable'] and r['skills']==[] and r['note']
asyncio.run(unit())

from tests.pg import temporary_database
from tests.test_artifacts import H,env
async def worker():
 with tempfile.TemporaryDirectory() as td,temporary_database() as dsn:
  with patch.dict(os.environ,env(td,dsn),clear=True):
   from app.worker import create_app
   app=create_app()
   async with real(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
    r=await c.post('/fingerprint',json={'targets':['https://other.example/']},headers=H)
    assert r.status_code==403,r.text
    async def site(req):return httpx.Response(200,headers={'x-powered-by':'Next.js'},text='')
    with patch('httpx.AsyncClient',routed(site)):
     r=await c.post('/fingerprint',json={'targets':['http://localhost/']},headers=H)
    assert r.status_code==200 and r.json()[0]['skills']==['frameworks/nextjs'],r.text
    r=await c.post('/fingerprint',json={'targets':['http://localhost/']},headers={k:v for k,v in H.items() if k!='X-Worker-Token'})
    assert r.status_code==401
asyncio.run(worker())

async def console():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.web import create_app
   from app.common import database
   app=create_app()
   with database() as c:c.execute('INSERT INTO sessions VALUES (?,?,?,?)',('one','one','csrf-one',time.time()+900))
   cookie=TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':'one'}).encode())).decode()
   calls=[]
   async def remote(req):
    calls.append(req)
    return httpx.Response(200,json=[{'url':'http://localhost/','reachable':True,'technologies':['Next.js'],'skills':['frameworks/nextjs'],'note':''}])
   async with real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c:
    c.cookies.set('strix_session',cookie)
    h={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-one'}
    with patch('httpx.AsyncClient',routed(remote)):
     with database() as db:db.execute("UPDATE workspaces SET hosts=?::jsonb WHERE id='default'",(json.dumps(['localhost','scope-only.example']),))
     r=await c.post('/api/fingerprint',headers=h,json={'targets':['https://scope-only.example/']})
     assert len(calls)==1 and json.loads(calls[0].content)=={'targets':['https://scope-only.example/']},'detection follows the Settings scope, not the env allowlist';calls.clear()
     r=await c.post('/api/fingerprint',headers=h,json={'targets':['https://evil.example/']})
     assert r.status_code==200 and r.json()[0]['reachable'] is False and not calls,'a host off the allowlist never reaches the Worker'
     r=await c.post('/api/fingerprint',headers=h,json={'targets':['http://localhost/','https://evil.example/']})
     assert r.status_code==200 and [x['url'] for x in r.json()]==['http://localhost/','https://evil.example/'],r.text
     assert len(calls)==1 and calls[0].url.path=='/fingerprint' and calls[0].headers['x-approved-target']=='localhost'
     assert json.loads(calls[0].content)=={'targets':['http://localhost/']}
     r=await c.post('/api/fingerprint',headers={'Origin':'http://localhost:8787'},json={'targets':['http://localhost/']})
     assert r.status_code==403,'CSRF token required'
asyncio.run(console())

src=(R/'frontend/src/main.jsx').read_text()
for goal in ['Full check of my web app','Logins and account security','Roles and data separation','API check','Quick health check']:assert goal in src,goal
assert "'/api/fingerprint'" in src and '>Customize<' in src
print('Passed: goals, one-request technology detection and a Customize section.')
