"""0.11: the `persona` helper hands a running scan its persona secrets; stored output never contains them."""
import os,sys,pathlib,asyncio,json,tempfile,socket,urllib.parse,base64
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
from tests.test_artifacts import H,env,body,wait
from app.totp import totp
from app.redact import redact, redaction_values
PW='Buyer "Pass" 12345&x';TOTP='JBSWY3DPEHPK3PXP'
bundle=[{'name':'buyer-a','role':'Buyer','login_url':'http://localhost/login','username':'buyer@example.test','login_method':'password_totp','password':PW,'totp_secret':TOTP}]

# Unit: every encoded form of a secret is replaced with its label.
vals=redaction_values(bundle,'helper-token-abcdef')
blob=f'a {PW} b {urllib.parse.quote(PW)} c {urllib.parse.quote_plus(PW)} d {json.dumps(PW)[1:-1]} e helper-token-abcdef'.encode()
out=redact(blob,vals)
for form in (PW,urllib.parse.quote(PW),urllib.parse.quote_plus(PW),json.dumps(PW)[1:-1],'helper-token-abcdef'):assert form.encode() not in out,form
assert b'[persona buyer-a secret]' in out

def free_port():
 s=socket.socket();s.bind(('127.0.0.1',0));p=s.getsockname()[1];s.close();return p
async def main():
 port=free_port()
 with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ,env(td,dsn)|{'PERSONA_HELPER_PORT':str(port)},clear=True):
  from app.worker import create_app
  from app.common import database
  app=create_app()
  async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
   server=app.state.persona_helper
   assert {s.getsockname()[0] for s in server.sockets}=={'127.0.0.1'},'helper listens on loopback only'
   helper=app.state.persona_tokens
   helper['t'*40]=('job-x',bundle)
   async with httpx.AsyncClient(base_url=f'http://127.0.0.1:{port}',trust_env=False) as h:
    auth={'Authorization':'Bearer '+'t'*40}
    r=await h.get('/helper/password/buyer-a',headers=auth);assert r.status_code==200 and r.text==PW,r.text
    r=await h.get('/helper/code/buyer-a',headers=auth);assert r.status_code==200 and r.text in {totp(TOTP),totp(TOTP,at=__import__('time').time()-30)},r.text
    assert (await h.get('/helper/password/buyer-a',headers={'Authorization':'Bearer wrong'})).status_code==401
    assert (await h.get('/helper/totp_secret/buyer-a',headers=auth)).status_code==404
    assert (await h.get('/helper/password/nobody',headers=auth)).status_code==404
    r=await h.get('/helper/link/buyer-a',headers=auth);assert r.status_code==404 and 'no test inbox' in r.text,r.text
    r=await h.get('/helper/list/-',headers=auth);assert 'buyer-a' in r.text and PW not in r.text
    import subprocess
    run=lambda *a,**e:subprocess.run([sys.executable,str(R/'runtime'/'persona'),*a],capture_output=True,text=True,env={'PATH':os.environ['PATH']}|e)
    got=await asyncio.to_thread(run,'password','buyer-a',PERSONA_HELPER_URL=f'http://127.0.0.1:{port}',PERSONA_HELPER_TOKEN='t'*40)
    assert got.returncode==0 and got.stdout.strip()==PW,got
    got=await asyncio.to_thread(run,'password','buyer-a')
    assert got.returncode==1 and 'no personas' in got.stderr
    got=await asyncio.to_thread(run,'password','nobody',PERSONA_HELPER_URL=f'http://127.0.0.1:{port}',PERSONA_HELPER_TOKEN='t'*40)
    assert got.returncode==1 and 'No persona named nobody' in got.stderr,got
   del helper['t'*40]
   j=(await c.post('/jobs',json={'scan':body('http://localhost/persona'),'persona_bundle':bundle},headers=H)).json()['id']
   d=await wait(c,j,{'completed'})
   assert app.state.persona_tokens=={},'tokens dropped when the job ends'
   with database() as db:
    stored={r['kind']:bytes(r['content']) for r in db.execute('SELECT kind,content FROM job_artifacts WHERE job_id=?',(j,))}
    prog=db.execute('SELECT snapshot::text AS s, log_tail FROM job_progress WHERE job_id=?',(j,)).fetchone()
   everything=b''.join(stored.values())+prog['s'].encode()+bytes(prog['log_tail'] or b'')+json.dumps(d).encode()
   for form in (PW,urllib.parse.quote(PW),urllib.parse.quote_plus(PW),json.dumps(PW)[1:-1]):
    assert form.encode() not in everything,('leaked',form)
   assert b'[persona buyer-a secret]' in stored['log_tail'] and b'[persona buyer-a secret]' in stored['report'] and b'[persona buyer-a secret]' in stored['agent_map'] and b'[persona buyer-a secret]' in stored['findings'],stored.keys()
   assert b'"text": "terminal_execute"' in stored['run_events'] and b'persona buyer-a' not in stored['run_events'],'a step with only free-text arguments shows the tool name, never their values'
asyncio.run(main())
src=(R/'runtime'/'railway_backend.py').read_text();assert 'PERSONA_HELPER_TOKEN' in src
assert 'install -m 755 /opt/railgenius/persona /usr/local/bin/persona' in (R/'deploy'/'railway'/'worker.Dockerfile').read_text()
print('Passed: the persona helper serves secrets to its own scan only, and every stored output is scrubbed.')
