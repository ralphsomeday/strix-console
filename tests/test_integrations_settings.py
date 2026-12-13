import asyncio,sys,pathlib
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from tests.schedule_fixture import world
SLACK='https://hooks.slack.com/services/T000/B000/SECRETSLACKPART'

async def main():
 async with world(INTEGRATIONS_PUBLIC_URL='https://console.example.test') as W:
  one,two=W.one,W.two
  g=(await one.get('/api/integrations')).json()
  assert g['slack']['connected'] is False and g['linear']['connected'] is False
  r=await one.put('/api/integrations/slack',json={'url':'https://evil.example/services/x','channel_label':'#security'})
  assert r.status_code==422 and 'hooks.slack.com' in r.json()['detail']
  r=await one.put('/api/integrations/slack',json={'url':SLACK,'channel_label':'#security'});assert r.status_code==200,r.text
  g=await one.get('/api/integrations');assert 'SECRETSLACKPART' not in g.text and 'hooks.slack.com/services' not in g.text
  g=g.json()['slack'];assert g['connected'] and g['channel_label']=='#security' and g['connected_by_name']=='Alex'
  assert (await one.post('/api/integrations/slack/test')).status_code==200
  assert W.slack_posts[-1]['text']=='Strix Console is connected to this channel.'
  W.slack_fail=404
  r=await one.post('/api/integrations/slack/test');assert r.status_code==422 and 'reconnect' in r.json()['detail'].lower()
  assert 'SECRETSLACKPART' not in r.text
  W.slack_fail=None
  assert (await one.post('/api/integrations/slack/test')).status_code==200
  W.slack_fail=500
  r=await one.post('/api/integrations/slack/test');assert r.status_code==422
  assert (await one.get('/api/integrations')).json()['slack']['last_error'] is None,'Slack being down is not a reason to reconnect'
  W.slack_fail=None
  # another workspace sees nothing
  g=(await one.get('/api/integrations',headers={'X-Workspace':W.B})).json();assert not g['slack']['connected']

  W.linear_fail=401
  r=await one.post('/api/integrations/linear/teams',json={'api_key':'lin_api_bad'});assert r.status_code==422 and 'rejected the API key' in r.json()['detail']
  W.linear_fail=None
  r=await one.post('/api/integrations/linear/teams',json={'api_key':'lin_api_GOODSECRET'});assert r.json()['teams']==[{'id':'team-1','key':'ENG','name':'Engineering'}]
  r=await one.post('/api/integrations/linear/teams',json={'api_key':'lin_api_GOODSECRET','team_id':'team-1'});assert r.json()['labels']==[{'id':'lab-1','name':'security'}]
  r=await one.put('/api/integrations/linear',json={'team_id':'team-1','include_steps':True});assert r.status_code==422,'a first connection needs the key'
  r=await one.put('/api/integrations/linear',json={'api_key':'lin_api_GOODSECRET','team_id':'team-1','label_id':'lab-1','include_steps':True})
  assert r.status_code==200,r.text
  hook=[c for c in W.linear_calls if c[0]=='webhookCreate'][-1][1]['input']
  assert hook['url']=='https://console.example.test/api/integrations/linear/webhook/default' and hook['teamId']=='team-1' and len(hook['secret'])>=32
  g=await one.get('/api/integrations');assert 'GOODSECRET' not in g.text and hook['secret'] not in g.text
  L=g.json()['linear'];assert L['connected'] and L['two_way'] and L['team_name']=='Engineering' and L['team_key']=='ENG' and L['label_name']=='security' and L['include_steps']
  # update without re-entering the key keeps the key
  r=await one.post('/api/integrations/linear/teams',json={});assert r.json()['teams'][0]['id']=='team-1','the saved key lists teams'
  r=await one.put('/api/integrations/linear',json={'team_id':'team-1','include_steps':False});assert r.status_code==200,r.text
  assert [c for c in W.linear_calls if c[0]=='team'][-1][2]=='lin_api_GOODSECRET'
  assert (await one.get('/api/integrations')).json()['linear']['include_steps'] is False
  r=await one.delete('/api/integrations/linear');assert r.status_code==200
  assert W.linear_calls[-1][0]=='webhookDelete' and W.linear_calls[-1][1]=={'id':'wh-1'}
  assert (await one.get('/api/integrations')).json()['linear']['connected'] is False
  # not an admin: connected one way, saying why
  W.linear_admin=False
  r=await one.put('/api/integrations/linear',json={'api_key':'lin_api_GOODSECRET','team_id':'team-1','include_steps':True});assert r.status_code==200,r.text
  L=(await one.get('/api/integrations')).json()['linear'];assert L['connected'] and not L['two_way'] and 'admin' in L['one_way_reason']
  assert (await one.delete('/api/integrations/slack')).status_code==200
  assert (await one.get('/api/integrations')).json()['slack']['connected'] is False
  assert (await W.anon.get('/api/integrations')).status_code==401
 async with world() as W:  # a Console on localhost can't be reached by Linear
  r=await W.one.put('/api/integrations/linear',json={'api_key':'lin_api_k','team_id':'team-1','include_steps':True});assert r.status_code==200,r.text
  assert not any(c[0]=='webhookCreate' for c in W.linear_calls)
  L=(await W.one.get('/api/integrations')).json()['linear'];assert not L['two_way'] and "isn't reachable from the internet" in L['one_way_reason']
 print('Passed: Slack and Linear connect per workspace with sealed secrets, test message, one-way fallback, disconnect.')
asyncio.run(main())
