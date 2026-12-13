"""Stage 5: persona test inboxes — mail.tm, testmail.app, Mailosaur and own-domain webhook. No network: recorded shapes."""
import sys,pathlib,json,time
import httpx
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from app.inbox import extract_links_and_codes, create_inbox, latest_message, InboxError

links,codes=extract_links_and_codes('Your code is 482913. Or open https://staging.example.com/magic?t=abc&amp;u=1 now.','<a href="https://staging.example.com/magic?t=abc&amp;u=1">Sign in</a> <a href="https://x.example/unsub">x</a>')
assert links==['https://staging.example.com/magic?t=abc&u=1','https://x.example/unsub'] and codes==['482913'],(links,codes)
assert extract_links_and_codes('Call 2026 or 123456789','')[1]==[],'years and long numbers are not codes'

NOW=time.time()
def iso(t):return time.strftime('%Y-%m-%dT%H:%M:%S+00:00',time.gmtime(t))
def mailtm(req):
 p=req.url.path
 if p=='/domains':return httpx.Response(200,json={'hydra:member':[{'domain':'inactive.test','isActive':False},{'domain':'mail.example','isActive':True}]})
 if p=='/accounts':
  b=json.loads(req.content);assert b['address'].startswith('buyer-a-') and b['address'].endswith('@mail.example') and len(b['password'])>=24
  return httpx.Response(201,json={'id':'acc1','address':b['address']})
 if p=='/token':return httpx.Response(200,json={'token':'tok'})
 assert req.headers['authorization']=='Bearer tok'
 if p=='/messages':return httpx.Response(200,json={'hydra:member':[{'id':'new','createdAt':iso(NOW+5)},{'id':'old','createdAt':iso(NOW-600)}]})
 if p=='/messages/new':return httpx.Response(200,json={'id':'new','createdAt':iso(NOW+5),'from':{'address':'no-reply@staging.example.com'},'subject':'Sign in','text':'','html':['<p>Use <a href="https://staging.example.com/login/verify?token=XYZ">this link</a></p>']})
 return httpx.Response(404)
c=httpx.Client(transport=httpx.MockTransport(mailtm),base_url='https://api.mail.tm')
creds=create_inbox('mailtm','buyer-a',client=c,settings={})
assert creds['provider']=='mailtm' and creds['address'].endswith('@mail.example') and creds['password'] and creds['account_id']=='acc1'
m=latest_message(creds,since=NOW,client=c)
assert m['id']=='new' and m['links']==['https://staging.example.com/login/verify?token=XYZ'] and m['subject']=='Sign in','html-only mail still yields its link'
assert latest_message(creds,since=NOW+60,client=c) is None,'older mail is ignored'
rl=httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(429)))
try:create_inbox('mailtm','x',client=rl,settings={});raise AssertionError
except InboxError as e:assert 'rate-limiting' in str(e)

def testmail(req):
 q=dict(req.url.params);assert q['apikey']=='K' and q['namespace']=='ns1' and q['tag']=='buyer-a' and int(q['timestamp_from'])==int(NOW*1000)
 return httpx.Response(200,json={'result':'success','emails':[{'id':'e1','timestamp':int(NOW*1000)+10,'from':'a@b','subject':'Code','text':'Your code: 771204','html':''}]})
c=httpx.Client(transport=httpx.MockTransport(testmail))
t=create_inbox('testmail','buyer-a',client=c,settings={'TESTMAIL_API_KEY':'K','TESTMAIL_NAMESPACE':'ns1'})
assert t['address']=='ns1.buyer-a@inbox.testmail.app'
m=latest_message(t,since=NOW,client=c,settings={'TESTMAIL_API_KEY':'K'});assert m['codes']==['771204']
try:create_inbox('testmail','x',client=c,settings={});raise AssertionError
except InboxError as e:assert 'TESTMAIL_API_KEY' in str(e)

def mailosaur(req):
 assert req.headers['authorization'].startswith('Basic ')
 if req.url.path=='/api/messages/search':
  assert req.url.params['server']=='srv1' and json.loads(req.content)=={'sentTo':'buyer-a@srv1.mailosaur.net'}
  return httpx.Response(200,json={'items':[{'id':'m1','received':iso(NOW+3)}]})
 return httpx.Response(200,json={'id':'m1','received':iso(NOW+3),'from':[{'email':'x@y'}],'subject':'Link','text':{'body':'Open https://staging.example.com/l/1'},'html':{'body':''}})
c=httpx.Client(transport=httpx.MockTransport(mailosaur))
o=create_inbox('mailosaur','buyer-a',client=c,settings={'MAILOSAUR_API_KEY':'k','MAILOSAUR_SERVER':'srv1'})
assert o['address']=='buyer-a@srv1.mailosaur.net'
assert latest_message(o,since=NOW,client=c,settings={'MAILOSAUR_API_KEY':'k'})['links']==['https://staging.example.com/l/1']

w=create_inbox('webhook','buyer-a',client=c,settings={'INBOUND_DOMAIN':'qa.example.com'})
assert w['address']=='buyer-a@qa.example.com'
try:create_inbox('webhook','x',client=c,settings={});raise AssertionError
except InboxError as e:assert 'INBOUND_DOMAIN' in str(e)
print('Passed: inbox providers create addresses and fetch the newest link or code after a given time.')
