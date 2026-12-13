"""Stage 5: own-domain inbound mail — a public secret webhook stores mail for persona addresses; the Worker reads it privately."""
import os,sys,pathlib,asyncio,time
from email.message import EmailMessage
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from tests.pg import temporary_database
SECRET='i'*40
def mime(to,subject='Sign in to staging',link='https://staging.example.com/login/verify?token=XYZ',date=None):
 m=EmailMessage();m['From']='no-reply@staging.example.com';m['To']=to;m['Subject']=subject
 m['Date']=time.strftime('%a, %d %b %Y %H:%M:%S +0000',time.gmtime(date or time.time()));m['Message-ID']='<m-%s@x>'%subject.replace(' ','')
 m.set_content('Use your link.');m.add_alternative(f'<p><a href="{link}">Sign in</a></p>',subtype='html');return m.as_bytes()
async def main():
 with temporary_database() as dsn:
  env={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'c','OIDC_CLIENT_SECRET':'t'*40,'SESSION_SECRET':'s'*40,'SETTINGS_ENCRYPTION_KEY':'e'*40,'WORKER_TOKEN':'w'*40,'WORKER_URL':'http://worker.internal','DATABASE_URL':dsn,'SCAN_ALLOWED_HOSTS':'localhost','MAX_SCAN_BUDGET_USD':'1','PERSONA_SECRET':'p'*48,'INBOUND_SECRET':SECRET,'INBOUND_DOMAIN':'qa.example.com'}
  with patch.dict(os.environ,env,clear=True):
   from app.common import database
   from app.web import create_app
   from app.personas import seal
   app=create_app();now=time.time()
   with database() as c:c.execute('INSERT INTO personas (id,name,role,login_url,username,login_method,sealed_secrets,inbox_provider,inbox_address,created,updated) VALUES (?,?,?,?,?,?,?,?,?,?,?)',('p1','buyer-a','Buyer','http://localhost/login','buyer-a@qa.example.com','email_link',seal({}),'webhook','buyer-a@qa.example.com',now,now))
   T=httpx.ASGITransport(app=app)
   async with httpx.AsyncClient(transport=T,base_url='http://localhost:8787') as pub, httpx.AsyncClient(transport=T,base_url='http://console.railway.internal:8080') as internal:
    assert (await pub.post('/inbound/'+'x'*40,content=mime('buyer-a@qa.example.com'),headers={'Content-Type':'message/rfc822'})).status_code==404,'wrong secret'
    r=await pub.post('/inbound/'+SECRET,content=mime('stranger@qa.example.com'),headers={'Content-Type':'message/rfc822'});assert r.status_code==202
    r=await pub.post('/inbound/'+SECRET,content=b'x'*(1024*1024+1),headers={'Content-Type':'message/rfc822'});assert r.status_code==202
    with database() as c:assert c.execute('SELECT count(*) AS n FROM persona_mail').fetchone()['n']==0,'unknown recipient and oversize mail are not stored'
    # Cloudflare Email Worker: raw MIME, recipient in a header
    r=await pub.post('/inbound/'+SECRET,content=mime('Buyer-A@QA.example.com',subject='Old',date=now-30),headers={'Content-Type':'message/rfc822','X-Envelope-To':'Buyer-A@QA.example.com'});assert r.status_code==202
    # SendGrid Inbound Parse with "raw": multipart fields `to` and `email`
    r=await pub.post('/inbound/'+SECRET,files={'to':(None,'buyer-a@qa.example.com'),'email':(None,mime('buyer-a@qa.example.com',subject='New',link='https://staging.example.com/l/new'))});assert r.status_code==202
    with database() as c:assert c.execute('SELECT count(*) AS n FROM persona_mail').fetchone()['n']==2
    path='/internal/persona-mail/buyer-a@qa.example.com'
    assert (await internal.get(path,params={'since':now-60})).status_code==401,'Worker token required'
    assert (await pub.get(path,params={'since':now-60},headers={'X-Worker-Token':'w'*40})).status_code==404,'not served on the public host'
    r=await internal.get(path,params={'since':now-60},headers={'X-Worker-Token':'w'*40});assert r.status_code==200,r.text
    assert r.json()['links']==['https://staging.example.com/l/new'] and r.json()['subject']=='New',r.json()
    r=await internal.get(path,params={'since':now+3600},headers={'X-Worker-Token':'w'*40});assert r.status_code==404,'nothing newer'
    with database() as c:c.execute("UPDATE persona_mail SET received=? WHERE address='buyer-a@qa.example.com'",(now-8*86400,))
    await pub.post('/inbound/'+SECRET,content=mime('stranger@qa.example.com'),headers={'Content-Type':'message/rfc822'})
    with database() as c:assert c.execute('SELECT count(*) AS n FROM persona_mail').fetchone()['n']==0,'mail older than 7 days is purged'
 print('Passed: inbound mail is stored only for persona addresses, behind a secret, and read only by the Worker on the private network.')
asyncio.run(main())
