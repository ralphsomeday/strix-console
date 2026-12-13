"""0.14.7: a workspace can have a logo. Uploads are PNG, JPEG or WebP up to 1 MB; the Console re-encodes them as a PNG of
at most 256 px (no SVG, no metadata, no polyglots) and serves them with a locked-down content type."""
import os,sys,pathlib,asyncio,json,base64,time,io
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
from PIL import Image
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
def img(fmt,size=(600,300)):
 b=io.BytesIO();Image.new('RGB',size,(200,240,100)).save(b,fmt);return b.getvalue()
async def main():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'PERSONA_SECRET':'p'*48,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost,admin.localhost,b.localhost','MAX_SCAN_BUDGET_USD':'1'}
  with patch.dict(os.environ,env,clear=True):
   from app.common import database
   from app.web import create_app
   app=create_app()
   with database() as c:c.execute('INSERT INTO sessions VALUES (?,?,?,?)',('one','one','csrf-one',time.time()+900))
   cookie=TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':'one'}).encode())).decode()
   real=httpx.AsyncClient
   async def remote(req):
    if req.url.path=='/jobs/count':return httpx.Response(200,json={'n':0})
    return httpx.Response(200,json={'ready':False,'fixture':False,'allowed_hosts':['localhost'],'max_budget_usd':1,'max_scan_minutes':240,'max_agent_turns':500})
   def mock(*a,**kw):kw['transport']=httpx.MockTransport(remote);return real(*a,**kw)
   import app.web as web
   with patch.object(web.httpx,'AsyncClient',mock):
    async with real(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c:
     c.cookies.set('strix_session',cookie);h={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-one'}
     me=(await c.get('/api/me')).json();assert me['workspace']['logo'] is None,me['workspace']
     assert (await c.get('/api/workspaces/default/logo')).status_code==404
     assert (await c.put('/api/workspaces/default/logo',headers={'Origin':'http://localhost:8787','Content-Type':'image/png'},content=img('PNG'))).status_code==403,'CSRF required'
     for bad,ct in ((b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>','image/svg+xml'),(b'GIF89a'+b'0'*50,'image/gif'),(b'not an image','image/png')):
      r=await c.put('/api/workspaces/default/logo',headers=h|{'Content-Type':ct},content=bad);assert r.status_code==422,(ct,r.status_code,r.text)
     r=await c.put('/api/workspaces/default/logo',headers=h|{'Content-Type':'image/png'},content=b'\x89PNG'+b'0'*(1024*1024+10));assert r.status_code==413,r.status_code
     for fmt in ('PNG','JPEG','WEBP'):
      r=await c.put('/api/workspaces/default/logo',headers=h|{'Content-Type':'image/'+fmt.lower()},content=img(fmt));assert r.status_code==200,(fmt,r.text)
     url=r.json()['logo'];assert url.startswith('/api/workspaces/default/logo?v='),url
     g=await c.get(url);assert g.status_code==200 and g.headers['content-type']=='image/png' and g.headers['x-content-type-options']=='nosniff' and "default-src 'none'" in g.headers['content-security-policy']
     out=Image.open(io.BytesIO(g.content));assert out.format=='PNG' and max(out.size)<=256 and out.size==(256,128),out.size
     assert (await c.get('/api/me')).json()['workspace']['logo']==url
     ws=(await c.get('/api/workspaces')).json()['workspaces'];assert ws[0]['logo']==url
     assert (await c.put('/api/workspaces/nope/logo',headers=h|{'Content-Type':'image/png'},content=img('PNG'))).status_code==404
     assert (await c.delete('/api/workspaces/default/logo',headers=h)).status_code==200
     assert (await c.get('/api/me')).json()['workspace']['logo'] is None and (await c.get(url)).status_code==404
asyncio.run(main())
src=(R/'frontend/src/main.jsx').read_text()
assert 'function WorkspaceLogo' in src and 'accept="image/png,image/jpeg,image/webp"' in src and 'Remove logo' in src,'upload, show and remove the logo'
print('Passed: workspace logos upload as PNG/JPEG/WebP, are re-encoded, served safely, shown and removable.')
