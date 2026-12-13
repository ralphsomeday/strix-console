"""0.11: workspace personas — write-only sealed secrets, description and avatar, attached to environments."""
import os,sys,pathlib,asyncio,json,base64,time
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
PW='Corr3ct-Horse-Battery';TOTP='JBSWY3DPEHPK3PXP'
async def main():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'test-client','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost','MAX_SCAN_BUDGET_USD':'1','PERSONA_SECRET':'p'*48}
  with patch.dict(os.environ,env|{'PERSONA_SECRET':''},clear=True):
   from app.web import create_app
   try:create_app();raise AssertionError('starts without PERSONA_SECRET')
   except RuntimeError as e:assert 'PERSONA_SECRET' in str(e)
  with patch.dict(os.environ,env,clear=True):
   from app.common import database
   from app.web import create_app
   from app.personas import unseal
   app=create_app()
   with database() as c:c.execute('INSERT INTO sessions VALUES (?,?,?,?)',('one','one','csrf-one',time.time()+900))
   cookie=TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':'one'}).encode())).decode()
   async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c:
    c.cookies.set('strix_session',cookie);h={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-one'}
    base={'name':'buyer-a','role':'Buyer','description':'Logs in as a home buyer with one saved search','avatar':'teal','login_url':'http://localhost/login','username':'buyer@example.test','login_method':'password_totp','password':PW,'totp_secret':TOTP}
    r=await c.post('/api/personas',headers=h,json=base);assert r.status_code==200,r.text;p=r.json()
    assert PW not in r.text and TOTP not in r.text and p['secrets_saved']==['password','totp_secret'] and p['avatar']=='teal' and p['description'].startswith('Logs in'),p
    lst=(await c.get('/api/personas')).text;assert PW not in lst and TOTP not in lst and 'buyer-a' in lst
    with database() as db:blob=bytes(db.execute('SELECT sealed_secrets FROM personas').fetchone()['sealed_secrets'])
    assert PW.encode() not in blob and unseal(blob)=={'password':PW,'totp_secret':TOTP}
    r=await c.put(f"/api/personas/{p['id']}",headers=h,json={k:v for k,v in base.items() if k not in ('password','totp_secret')}|{'role':'Home buyer'})
    assert r.status_code==200 and r.json()['role']=='Home buyer',r.text
    with database() as db:assert unseal(bytes(db.execute('SELECT sealed_secrets FROM personas').fetchone()['sealed_secrets']))['password']==PW,'secrets kept when left empty'
    assert (await c.post('/api/personas',headers=h,json=base|{'name':'b2','totp_secret':'not base32!'})).status_code==422
    assert (await c.post('/api/personas',headers=h,json=base|{'name':'b3','totp_secret':None})).status_code==422,'password_totp needs a TOTP secret'
    assert (await c.post('/api/personas',headers=h,json=base|{'name':'b4','password':'abc'})).status_code==422,'secrets under 4 characters cannot be redacted'
    assert (await c.post('/api/personas',headers=h,json=base|{'name':'b5','login_url':'https://evil.example/login'})).status_code==422,'login URL must be in scope'
    assert (await c.post('/api/personas',headers=h,json=base)).status_code==409,'unique name'
    assert (await c.post('/api/personas',json=base|{'name':'b6'})).status_code==403,'CSRF'
    with database() as db:
     for i in range(49):db.execute("INSERT INTO personas (id,name,role,login_url,username,login_method,sealed_secrets,created,updated) VALUES (?,?,?,?,?,?,?,?,?)",(f'x{i}',f'x{i}','r','http://localhost/','u','password',b'x',0,0))
    assert (await c.post('/api/personas',headers=h,json=base|{'name':'b7'})).status_code==409,'51st refused'
    # moved into an environment it belongs there; deleting the persona removes it from the environment
    with database() as db:db.execute("DELETE FROM personas WHERE id = ANY(?)",([f'x{i}' for i in range(49)],))
    a=(await c.post('/api/applications',headers=h,json={'name':'Acme Shop'})).json()['id']
    e=(await c.post(f'/api/applications/{a}/environments',headers=h,json={'name':'Staging','targets':['http://localhost/']})).json()['id']
    r=await c.put(f"/api/personas/{p['id']}",headers=h,json=base|{'password':None,'totp_secret':None,'environment_id':e})
    assert r.status_code==200 and r.json()['environment']['id']==e and r.json()['login_url'].startswith('http://localhost/'),r.text
    assert (await c.get('/api/applications')).json()[0]['environments'][0]['personas']==[p['id']]
    assert (await c.delete(f"/api/personas/{p['id']}",headers=h)).status_code==200
    assert (await c.get('/api/applications')).json()[0]['environments'][0]['personas']==[]
asyncio.run(main())
src=(R/'frontend'/'src'/'main.jsx').read_text()
for name in ('function Personas(','function PersonaEditor(','function PersonaPicker(','function PersonaAvatar(','function PersonaActivity(','function Applications(','function EnvironmentEditor(','function SaveAsEnvironment('):assert name in src,name
editor=src[src.index('function PersonaEditor('):src.index('function PersonaPicker(')]
assert editor.count('type="password"')==1 and 'autoComplete="new-password"' in editor and 'leave empty to keep' in editor
assert 'defaultValue={persona.password' not in src and 'defaultValue={persona.totp' not in src and 'defaultValue={persona.session' not in src,'secrets are never prefilled'
assert '<NavLink to="/app/applications">' in src and '<NavLink to="/app/personas">' in src
assert 'personas:personaIds' in src,'the assessment form sends the chosen personas'
print('Passed: personas are sealed, write-only, validated, limited and attachable to environments.')
