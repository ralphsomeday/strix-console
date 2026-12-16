"""0.23.0: Claude reads and updates findings over MCP (/mcp) with a per-workspace access key. The key is stored as a hash,
works for one workspace, stops with its operator's access, and can never start scans, accept a risk or read secrets. A
false positive set by Claude is checked again by the next scan and reopens if it still reproduces."""
import asyncio, json, pathlib, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from tests.schedule_fixture import world
SLACK = 'https://hooks.slack.com/services/T0/B0/x'


def F(i, sev='high', **kw):
    return {'id': f'vuln-{i}', 'title': f'Finding {i}', 'severity': sev, 'endpoint': f'/api/e{i}', 'method': 'GET',
            'target': 'http://localhost/', 'description': 'desc'} | kw


async def main():
    async with world() as W:
        one, two, anon = W.one, W.two, W.anon

        async def rpc(method, params=None, key=None, **extra):
            headers = {'Accept': 'application/json, text/event-stream'} | ({'Authorization': 'Bearer ' + key} if key else {}) | extra
            return await anon.post('/mcp', headers=headers, json={'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}})

        async def tool(name, key, **args):
            r = await rpc('tools/call', {'name': name, 'arguments': args}, key)
            assert r.status_code == 200, r.text
            res = r.json()['result']
            return res.get('isError', False), res['content'][0]['text'], res.get('structuredContent')

        async def run(findings, status='completed'):
            r = await one.post(f'/api/environments/{W.env}/run', json={'plan_id': W.quick, 'targets': ['http://localhost/'], 'persona_ids': []})
            jid, at = r.json()['id'], time.time() + len(W.artifacts)
            W.jobs[jid] |= {'status': status, 'ended': at, 'target': 'http://localhost/', 'targets': ['http://localhost/'], 'budget_usd': .5}
            W.artifacts.append({'job_id': jid, 'created': at, 'content': {'job': {'workspace_id': 'default', 'status': status, 'targets': ['http://localhost/'], 'ended': at}, 'findings': findings}})
            await one.get('/api/findings')
            return jid

        # --- keys ---
        assert (await anon.post('/api/integrations/mcp/keys', json={'name': 'x'})).status_code == 401
        made = (await one.post('/api/integrations/mcp/keys', json={'name': 'Claude on call'})).json()
        key = made['key']
        assert key.startswith('strix_mcp_') and len(key) > 40 and made['url'] == 'http://localhost:8787/mcp'
        info = (await one.get('/api/integrations')).json()['mcp']
        assert [k['name'] for k in info['keys']] == ['Claude on call'] and info['keys'][0]['last_used'] is None and key not in json.dumps(info)
        assert info['reachable'] is False, 'localhost: Claude cannot reach it, and the card says so'
        with W.db() as c:
            assert key not in json.dumps([dict(r) for r in c.execute('SELECT * FROM mcp_keys')], default=str), 'only a hash is stored'

        # --- who gets in ---
        for bad in (None, 'strix_mcp_wrong', key + 'x'):
            r = await rpc('tools/list', key=bad)
            assert r.status_code == 401 and r.headers['www-authenticate'].startswith('Bearer') and r.json() == {'detail': 'Invalid access key'}
        r = await one.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})
        assert r.status_code == 401, 'a browser session is not enough: no cross-site use of a signed-in tab'
        assert (await rpc('tools/list', key=key, Origin='https://evil.example')).status_code == 403
        assert (await anon.get('/mcp', headers={'Authorization': 'Bearer ' + key})).status_code == 405, 'no event stream'
        r = await anon.post('/mcp', headers={'Authorization': 'Bearer ' + key}, content=b'{' + b' ' * 300_000)
        assert r.status_code == 413
        assert (await anon.post('/mcp', headers={'Authorization': 'Bearer ' + key}, content=b'nope')).json()['error']['code'] == -32700

        # --- protocol ---
        init = (await rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}}, key)).json()['result']
        assert init['protocolVersion'] == '2025-06-18' and init['capabilities'] == {'tools': {'listChanged': False}} and 'evidence' in init['instructions']
        assert (await rpc('initialize', {'protocolVersion': '1999-01-01'}, key)).json()['result']['protocolVersion'] == '2025-11-25'
        r = await anon.post('/mcp', headers={'Authorization': 'Bearer ' + key}, json={'jsonrpc': '2.0', 'method': 'notifications/initialized'})
        assert r.status_code == 202 and not r.content
        assert (await rpc('ping', key=key)).json()['result'] == {}
        assert (await rpc('nope', key=key)).json()['error']['code'] == -32601
        tools = {t['name']: t for t in (await rpc('tools/list', key=key)).json()['result']['tools']}
        assert set(tools) == {'list_assessments', 'get_report', 'list_findings', 'get_finding', 'update_findings'}, 'nothing that scans, spends or deletes'
        for n, t in tools.items():
            assert t['annotations']['readOnlyHint'] is (n != 'update_findings') and t['annotations']['destructiveHint'] is False
        status_enum = tools['update_findings']['inputSchema']['properties']['updates']['items']['properties']['status']['enum']
        assert status_enum == ['open', 'fixed', 'false_positive'], 'accepting a risk stays with people'

        # --- reading ---
        await one.put('/api/integrations/slack', json={'url': SLACK, 'channel_label': '#security'})
        j1 = await run([F(1), F(2, 'medium'), F(3, 'low')])
        W.details[j1] = [F(1) | {'poc_script_code': 'curl SECRET-POC'}]
        _, text, data = await tool('list_assessments', key)
        assert data['assessments'][0]['id'] == j1 and data['assessments'][0]['source'] == 'manual' and 'Shop' in text
        _, text, _ = await tool('get_report', key, assessment_id=j1)
        assert 'curl SECRET-POC' in text and '### F-1' in text and 'Console finding' in text
        _, _, data = await tool('list_findings', key, assessment_id=j1)
        ids = {f['title']: f['id'] for f in data['findings']}
        assert [f['ref'] for f in data['findings']] == ['F-1', 'F-2', 'F-3'] and len(ids) == 3
        assert len((await tool('list_findings', key, severity='high'))[2]['findings']) == 1
        _, text, data = await tool('get_finding', key, finding_id=ids['Finding 1'])
        assert data['finding']['status'] == 'open' and 'SECRET-POC' in text, 'one finding comes with its steps to reproduce'
        assert (await tool('get_finding', key, finding_id='nope'))[0] and (await tool('get_report', key, assessment_id='f' * 32))[0]
        assert (await tool('list_findings', key, status='bogus'))[0], 'a wrong filter is an error, not an empty list'

        # --- updating ---
        A, B, C = ids['Finding 1'], ids['Finding 2'], ids['Finding 3']
        bad, text, data = await tool('update_findings', key, updates=[
            {'finding_id': A, 'status': 'fixed', 'note': 'Ownership check added: https://github.com/acme/shop/pull/42'},
            {'finding_id': B, 'status': 'false_positive', 'note': 'The endpoint is public by design'},
            {'finding_id': C, 'status': 'false_positive'},
            {'finding_id': C, 'status': 'accepted', 'note': 'fine'},
            {'finding_id': 'missing', 'status': 'fixed', 'note': 'x'}])
        assert not bad and [u['finding_id'] for u in data['updated']] == [A, B] and len(data['rejected']) == 3, data
        assert 'note' in data['rejected'][0]['reason'] and 'person' in data['rejected'][1]['reason']
        seen = (await one.get('/api/findings/' + A)).json()
        assert seen['status'] == 'fixed' and 'pull/42' in seen['status_note'] and seen['status_by'] == 'Claude (key of Alex)'
        await W.app.state.deliver_outbox()
        post = json.dumps(W.slack_posts[-1], ensure_ascii=False)
        assert 'Claude updated 2 findings: 1 fixed, 1 false positive' in post and 'Finding 2' in post and 'SECRET-POC' not in post
        n = len(W.slack_posts)
        await tool('update_findings', key, updates=[{'finding_id': A, 'status': 'fixed', 'note': 'Ownership check added: https://github.com/acme/shop/pull/42'}])
        await W.app.state.deliver_outbox()
        assert len(W.slack_posts) == n, 'the same update again changes and posts nothing'
        _, text, _ = await tool('get_report', key, assessment_id=j1)
        assert 'Claude (key of Alex)' in text and 'mcp:' not in text, 'reports name who set it'

        assert (await anon.post('/mcp', headers={'Authorization': key}, json={'jsonrpc': '2.0', 'id': 1, 'method': 'ping'})).status_code == 200, 'a key typed without Bearer works'

        # --- the next scan ---
        await one.put(f'/api/findings/{C}/status', json={'status': 'false_positive', 'note': 'Checked by hand'})
        _, _, data = await tool('update_findings', key, updates=[{'finding_id': C, 'status': 'open'}])
        assert not data['updated'] and 'person decided' in data['rejected'][0]['reason'], 'Claude never overturns a person'
        with W.db() as c:  # a linked Linear issue follows, as for a person's change
            c.execute("INSERT INTO integrations (workspace_id, kind, sealed, settings, enabled) VALUES ('default','linear','x','{\"team_id\": \"team-1\"}',TRUE)")
            c.execute("INSERT INTO finding_links (finding_id, workspace_id, issue_id, issue_key, issue_url, team_id, last_state_type) VALUES (?,'default','i','ENG-1','u','team-1','completed')", (A,))
        await tool('update_findings', key, updates=[{'finding_id': A, 'status': 'open'}])
        with W.db() as c:
            move = c.execute("SELECT payload FROM integration_outbox WHERE kind='linear' AND event='set_state'").fetchone()['payload']
            assert move['state'] == 'todo' and 'Claude (key of Alex)' in move['body']
            c.execute("DELETE FROM finding_links"); c.execute("DELETE FROM integrations WHERE kind='linear'")
        await one.post(f'/api/environments/{W.env}/run', json={'plan_id': W.quick, 'targets': ['http://localhost/'], 'persona_ids': []})
        brief = W.sent[-1]['scan']['instructions']
        ai, human = brief.index('dismissed by an AI agent'), brief.index('Marked a false positive by the team')
        assert 'Finding 2' in brief[ai:human] if ai < human else 'Finding 2' in brief[ai:], 'the scan checks the AI dismissal once more'
        await run([F(1), F(2, 'medium'), F(3, 'low')])
        state = {t: (await one.get('/api/findings/' + i)).json() for t, i in ids.items()}
        assert state['Finding 2']['status'] == 'open' and state['Finding 2']['reopened'], 'still reproduces: an AI dismissal does not hide it'
        assert state['Finding 3']['status'] == 'false_positive', 'a person\'s decision keeps its meaning'

        # --- one workspace only ---
        other = (await one.post('/api/integrations/mcp/keys', headers={'X-Workspace': W.B}, json={'name': 'B'})).json()['key']
        assert (await tool('list_findings', other))[2]['findings'] == []
        assert (await tool('get_finding', other, finding_id=A))[0] and (await tool('get_report', other, assessment_id=j1))[0]
        assert (await tool('update_findings', other, updates=[{'finding_id': A, 'status': 'open'}]))[2]['updated'] == []
        assert (await tool('list_assessments', other))[2]['assessments'] == [], 'an assessment of another workspace is never listed'

        # --- access ends ---
        with W.db() as c:
            c.execute("UPDATE operator_profiles SET last_sign_in=? WHERE subject='one'", (time.time() - 31 * 86400,))
        assert (await rpc('tools/list', key=key)).status_code == 401, 'its operator has been away for 30 days'
        assert (await one.get('/api/integrations')).json()['mcp']['keys'][0]['paused'] is True
        with W.db() as c:
            c.execute("UPDATE operator_profiles SET last_sign_in=? WHERE subject='one'", (time.time(),))
        kid = (await one.get('/api/integrations')).json()['mcp']['keys'][0]
        assert kid['last_used'] and kid['created_by_name'] == 'Alex'
        assert (await one.delete('/api/integrations/mcp/keys/' + kid['id'], headers={'X-Workspace': W.B})).status_code == 404
        assert (await two.delete('/api/integrations/mcp/keys/' + kid['id'])).status_code == 200, 'any operator of the workspace can shut a key off'
        assert (await rpc('tools/list', key=key)).status_code == 401
        codes = [(await rpc('ping', key=other)).status_code for _ in range(130)]
        assert codes[0] == 200 and codes[-1] == 429, 'rate limited'


asyncio.run(main())
R = pathlib.Path(__file__).resolve().parents[1]
ui = (R / 'frontend/src/main.jsx').read_text()
for s in ('function ClaudeCard(', '<ClaudeCard', "'/api/integrations/mcp/keys'", 'Create access key', 'shown once', 'Revoke', 'Confirm false positive'):
    assert s in ui, s
print('Passed: MCP keys, protocol, tools, updates with Slack line, AI dismissals re-checked, workspace isolation, revocation.')
