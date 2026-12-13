"""0.12: email-link personas get a test inbox; the operator sees its mail; `persona link` hands agents the newest sign-in link."""
import os,sys,pathlib,asyncio,json,base64,time
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
NOW=time.time();SYSPATH=os.environ['PATH']
def iso(t):return time.strftime('%Y-%m-%dT%H:%M:%S+00:00',time.gmtime(t))
MAIL=[{'id':'new','createdAt':iso(NOW+5),'subject':'Your sign-in link','link':'https://localhost/login/verify?token=NEW'},
      {'id':'old','createdAt':iso(NOW-600),'subject':'Older','link':'https://localhost/login/verify?token=OLD'}]
created=[]
def mailtm(req):
 p=req.url.path
 if p=='/domains':return httpx.Response(200,json={'hydra:member':[{'domain':'mail.example','isActive':True}]})
 if p=='/accounts':b=json.loads(req.content);created.append(b);return httpx.Response(201,json={'id':'acc1','address':b['address']})
 if p=='/token':return httpx.Response(200,json={'token':'tok'})
 if p=='/messages':return httpx.Response(200,json={'hydra:member':[{'id':m['id'],'createdAt':m['createdAt']} for m in MAIL]})
 m=next(m for m in MAIL if p=='/messages/'+m['id'])
 return httpx.Response(200,json={'id':m['id'],'createdAt':m['createdAt'],'from':{'address':'no-reply@localhost'},'subject':m['subject'],'text':'Sign in: '+m['link']+' secret-body-text','html':[]})
mock=lambda:httpx.Client(transport=httpx.MockTransport(mailtm))
async def main():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'c','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost','MAX_SCAN_BUDGET_USD':'1','PERSONA_SECRET':'p'*48,'INBOX_PROVIDER':'mailtm'}
  with patch.dict(os.environ,env,clear=True), patch('app.inbox.client',mock):
   from app.common import database
   from app.web import create_app
   from app.personas import unseal
   app=create_app()
   with database() as c:c.execute('INSERT INTO sessions VALUES (?,?,?,?)',('one','one','csrf-one',time.time()+900))
   cookie=TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid':'one'}).encode())).decode()
   async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost:8787') as c:
    c.cookies.set('strix_session',cookie);h={'Origin':'http://localhost:8787','X-CSRF-Token':'csrf-one'}
    base={'name':'buyer-link','role':'Buyer','login_url':'http://localhost/login','username':'-','login_method':'email_link'}
    r=await c.post('/api/personas',headers=h,json=base);assert r.status_code==200,r.text;p=r.json()
    assert p['inbox_provider']=='mailtm' and p['inbox_address'].startswith('buyer-link-') and p['inbox_address'].endswith('@mail.example'),p
    assert p['username']==p['inbox_address'],'an email-link persona signs in with its inbox address'
    pw=created[0]['password'];assert pw not in r.text
    with database() as db:row=db.execute('SELECT * FROM personas WHERE id=?',(p['id'],)).fetchone()
    assert pw.encode() not in bytes(row['sealed_secrets']) and unseal(row['sealed_secrets'])['inbox']['password']==pw and row['inbox_address']==p['inbox_address']
    r=await c.put(f"/api/personas/{p['id']}",headers=h,json=base|{'role':'Home buyer'});assert r.status_code==200 and r.json()['inbox_address']==p['inbox_address'] and len(created)==1,'editing keeps the same inbox'
    r=await c.get(f"/api/personas/{p['id']}/inbox");assert r.status_code==200,r.text;msgs=r.json()
    assert [m['subject'] for m in msgs]==['Your sign-in link','Older'] and msgs[0]['links']==['https://localhost/login/verify?token=NEW'],msgs
    assert 'secret-body-text' not in r.text and pw not in r.text,'no raw bodies or inbox passwords'
    r=await c.post('/api/personas',headers=h,json=base|{'name':'b2','inbox_provider':'testmail'});assert r.status_code==409 and 'TESTMAIL_API_KEY' in r.text,r.text
    r=await c.post('/api/personas',headers=h,json=base|{'name':'b3','login_method':'password','password':'abcd1234','username':'b3@x','inbox_provider':'mailtm'})
    assert r.status_code==200 and r.json()['inbox_address'] and r.json()['username']=='b3@x','any persona may also get a test inbox'
    assert (await c.get('/api/personas/nope/inbox')).status_code==404
  # Worker side: the helper's `link` waits for mail that arrived after the scan started.
  with patch.dict(os.environ,env|{'PERSONA_LINK_WAIT':'0'},clear=True), patch('app.inbox.client',mock):
   from app import persona_helper
   creds=unseal(row['sealed_secrets'])['inbox']
   bundle=[{'name':'buyer-link','role':'Buyer','login_url':'http://localhost/login','username':p['inbox_address'],'login_method':'email_link','inbox':creds}]
   status,text=persona_helper.answer({'tok':('job',bundle,NOW)},'Bearer tok','link','buyer-link')
   assert status==200 and text=='link https://localhost/login/verify?token=NEW',(status,text)
   status,text=persona_helper.answer({'tok':('job',bundle,NOW+60)},'Bearer tok','link','buyer-link')
   assert status==404 and 'No sign-in email' in text,'mail from before the scan is ignored'
   status,text=persona_helper.answer({'tok':('job',[bundle[0]|{'inbox':None}],NOW)},'Bearer tok','link','buyer-link')
   assert status==404 and 'no test inbox' in text
   # A code mail with a logo, a help link and an off-site link: agents get the code and only links on the sign-in site.
   MAIL.insert(0,{'id':'code','createdAt':iso(NOW+9),'subject':'Code','link':'https://cdn.mailer.example/logo.png https://evil.example/phish Your code is 482913. Help: https://localhost/help'})
   status,text=persona_helper.answer({'tok':('job',bundle,NOW)},'Bearer tok','link','buyer-link')
   assert status==200 and text.splitlines()==['link https://localhost/help','code 482913'],(status,text)
   MAIL.pop(0)
   from app.redact import redaction_values
   assert creds['password'] in redaction_values(bundle,''),'the inbox password is redacted too'
  # Through the real `persona` command: mail arrives after the CLI's old 10 s timeout and is still delivered.
  import socket,subprocess
  sk=socket.socket();sk.bind(('127.0.0.1',0));port=sk.getsockname()[1];sk.close()
  arrive=time.time()+11
  def late():
   def handler(req):
    if req.url.path=='/messages' and time.time()<arrive:return httpx.Response(200,json={'hydra:member':[]})
    return mailtm(req)
   return httpx.Client(transport=httpx.MockTransport(handler))
  with patch.dict(os.environ,env|{'PERSONA_LINK_WAIT':'25'},clear=True), patch('app.inbox.client',late):
   from app import persona_helper
   server=await persona_helper.serve({'tok':('job',bundle,NOW)},port)
   try:
    got=await asyncio.to_thread(subprocess.run,[sys.executable,str(R/'runtime'/'persona'),'link','buyer-link'],capture_output=True,text=True,env={'PATH':SYSPATH,'PERSONA_HELPER_URL':f'http://127.0.0.1:{port}','PERSONA_HELPER_TOKEN':'tok'})
   finally:
    server.close()
   assert got.returncode==0 and got.stdout.strip()=='link https://localhost/login/verify?token=NEW',got
 ui=(R/'frontend'/'src'/'main.jsx').read_text()
 for phrase in ('Free public inbox from mail.tm','Private inbox from testmail.app','Private inbox from Mailosaur','Your own domain'):assert phrase in ui,phrase
 assert '/inbox`' in ui and 'PersonaInbox' in ui
 print('Passed: email-link personas get sealed test inboxes, the operator sees their mail, and agents get only fresh sign-in links.')
asyncio.run(main())
