import httpx,json,pathlib,time,hmac,hashlib,struct,html
from html.parser import HTMLParser
R=pathlib.Path(__file__).resolve().parents[1];s=json.loads((R/'.private/secrets.json').read_text());checks=[]
class Form(HTMLParser):
 def __init__(self,text):self.action=None;self.inputs={};super().__init__();self.feed(text)
 def handle_starttag(self,tag,attrs):
  a=dict(attrs)
  if tag=='form' and 'action'in a:self.action=html.unescape(a['action'])
  if tag=='input' and a.get('name'):self.inputs[a['name']]=a.get('value','')
def otp():
 b=hmac.new(__import__('base64').b32encode(bytes.fromhex(s['totp_secret'])),struct.pack('>Q',int(time.time())//30),hashlib.sha1).digest();i=b[-1]&15;return str((struct.unpack('>I',b[i:i+4])[0]&0x7fffffff)%1000000).zfill(6)
c=httpx.Client(base_url='http://localhost:8787',follow_redirects=False,trust_env=False)
assert c.get('/api/me').status_code==401;checks.append('anonymous API denied')
r=c.get('/login');assert r.status_code==302
assert 'code_challenge_method=S256' in r.headers['location'];checks.append('OIDC PKCE S256')
r=c.get(r.headers['location']);f=Form(r.text);assert f.action
# Browsers treat localhost as a secure context; httpx does not. Test-only cookie handling.
for cookie in c.cookies.jar:
 if cookie.domain.startswith('localhost'):cookie.secure=False
r=c.post(f.action,data={'username':'operator','password':s['operator_password'],'credentialId':''});f=Form(r.text)

assert 'otp' in f.inputs, 'Local Keycloak must require MFA';checks.append('Keycloak requires OTP')

for cookie in c.cookies.jar:
 if cookie.domain.startswith('localhost'):cookie.secure=False
r=c.post(f.action,data=f.inputs|{'otp':otp(),'login':'Sign In'})
assert r.status_code==302, 'Local MFA login failed'
r=c.get(r.headers['location']);assert r.status_code==303, 'OIDC callback failed';checks.append('real Keycloak code exchange and signed ID token accepted')
r=c.get('/api/me');assert r.status_code==200,r.text;m=r.json();assert m['fixture'];checks.append('authenticated API reaches private fixture worker')
h={'Origin':'http://localhost:8787','X-CSRF-Token':m['csrf']}
scan={'target':'http://localhost:8999','authorized':True,'budget_usd':.1,'timeout_minutes':1}
assert c.post('/api/jobs',json=scan).status_code==403;checks.append('CSRF/origin protection')
assert c.post('/api/jobs',json=scan|{'target':'https://example.com'},headers=h).status_code==403;checks.append('target allowlist enforced')
r=c.post('/api/jobs',json=scan,headers=h);assert r.status_code==202,r.text;j=r.json()['id']
for _ in range(30):
 r=c.get('/api/jobs/'+j);assert r.status_code==200,r.text
 if r.json()['status'] not in ['queued','running']:break
 time.sleep(.25)
assert r.json()['status']=='completed',r.text;checks.append('queued job runs to completion')
r=c.get('/api/jobs/'+j+'/report');assert r.status_code==200,r.text;assert 'FIXTURE' in r.text;checks.append('fixture report download clearly labeled')
r=c.post('/api/jobs',json=scan|{'target':'http://localhost:8999/cancel'},headers=h);assert r.status_code==202;r=c.post('/api/jobs/'+r.json()['id']+'/cancel',headers=h);assert r.json()['status']=='cancelled';checks.append('cancellation')
assert c.get('/github/connect').status_code==409;checks.append('unconfigured GitHub fails closed')
assert c.post('/logout',headers=h).status_code==200;assert c.get('/api/me').status_code==401;checks.append('server-side logout revokes session')
(R/'local-e2e-result.json').write_text(json.dumps({'checks':checks,'realAiScan':False,'realGithubConnection':False},indent=2));print(json.dumps(checks))
