"""0.16.0: Linear status both ways, signed webhooks, echoes ignored, and the Create Linear issue button."""
import asyncio, hashlib, hmac, json, sys, pathlib, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from tests.schedule_fixture import world


async def main():
    async with world(INTEGRATIONS_PUBLIC_URL='https://console.example.test') as W:
        one = W.one
        # two findings in Dev, from one run ingested before Linear is connected
        r = await one.post(f'/api/environments/{W.env}/run', json={'plan_id': W.quick, 'targets': ['http://localhost/'], 'persona_ids': []})
        jid = r.json()['id']
        W.jobs[jid] |= {'status': 'completed', 'ended': time.time()}
        W.artifacts.append({'job_id': jid, 'created': time.time(), 'content': {'job': {'workspace_id': 'default', 'status': 'completed',
            'targets': ['http://localhost/'], 'ended': time.time()}, 'findings': [
                {'id': 'v1', 'title': 'Missing rate limit', 'severity': 'medium', 'endpoint': '/login', 'method': 'POST', 'target': 'http://localhost/'},
                {'id': 'v2', 'title': 'Verbose errors', 'severity': 'low', 'endpoint': '/api', 'method': 'GET', 'target': 'http://localhost/'}]}})
        rows = (await one.get('/api/findings')).json()
        med = next(f['id'] for f in rows if f['severity'] == 'medium')
        low = next(f['id'] for f in rows if f['severity'] == 'low')
        assert all(f['linear'] is None for f in rows)

        d = (await one.get(f'/api/findings/{med}')).json()
        assert d['linear'] is None and d['linear_available'] is False
        r = await one.post(f'/api/findings/{med}/linear')
        assert r.status_code == 409 and 'Connect Linear' in r.json()['detail']
        assert (await one.put('/api/integrations/linear', json={'api_key': 'lin_api_k', 'team_id': 'team-1', 'include_steps': False})).status_code == 200
        hook = [c for c in W.linear_calls if c[0] == 'webhookCreate'][-1][1]['input']
        secret = hook['secret']
        assert (await one.get(f'/api/findings/{med}')).json()['linear_available'] is True

        # the button
        r = await one.post(f'/api/findings/{med}/linear')
        assert r.status_code == 200, r.text
        lin = r.json()['linear']
        assert lin['key'] == 'ENG-401' and lin['url'].endswith('ENG-401') and lin['synced'] is True and lin['state_type'] == 'unstarted'
        inp = [c for c in W.linear_calls if c[0] == 'issueCreate'][-1][1]['input']
        assert inp['priority'] == 3 and 'Steps to reproduce' not in inp['description']
        r = await one.post(f'/api/findings/{med}/linear')
        assert r.status_code == 409 and 'ENG-401' in r.json()['detail']
        assert next(f for f in (await one.get('/api/findings')).json() if f['id'] == med)['linear']['key'] == 'ENG-401'
        # another workspace can't reach it
        assert (await one.post(f'/api/findings/{med}/linear', headers={'X-Workspace': W.B})).status_code == 404

        async def hookcall(body, sig=None, ts=None, ws='default'):
            body = body | {'webhookTimestamp': ts if ts is not None else int(time.time() * 1000)}
            raw = json.dumps(body).encode()
            s = sig if sig is not None else hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
            return await W.anon.post(f'/api/integrations/linear/webhook/{ws}', content=raw,
                                     headers={'Linear-Signature': s, 'Content-Type': 'application/json'})

        def ev(state_type, prev='st-todo', action='update', issue='iss-1', actor='Dana'):
            return {'type': 'Issue', 'action': action, 'actor': {'name': actor},
                    'data': {'id': issue, 'identifier': 'ENG-401', 'state': {'type': state_type, 'name': state_type}},
                    'updatedFrom': {'stateId': prev} if prev else {}}

        async def finding(fid):
            return (await one.get(f'/api/findings/{fid}')).json()

        # Console → Linear: marking fixed moves the issue to Done with a comment
        r = await one.put(f'/api/findings/{med}/status', json={'status': 'fixed', 'note': 'Deployed the limiter'})
        assert r.status_code == 200 and r.json()['linear']['key'] == 'ENG-401'
        await W.app.state.deliver_outbox()
        upd = [c for c in W.linear_calls if c[0] == 'issueUpdate']
        assert upd[-1][1] == {'id': 'iss-1', 'input': {'stateId': 'st-done'}}
        body = [c for c in W.linear_calls if c[0] == 'commentCreate'][-1][1]['input']['body']
        assert 'Marked fixed in Strix by Alex' in body and 'Deployed the limiter' in body
        # its echo from Linear changes nothing (Focus 3)
        calls = len(W.linear_calls)
        r = await hookcall(ev('completed'))
        assert r.status_code == 200
        f = await finding(med)
        assert f['status'] == 'fixed' and f['status_note'] == 'Deployed the limiter' and len(W.linear_calls) == calls
        # bad signature, stale timestamp: 401, nothing changes
        assert (await hookcall(ev('unstarted', prev='st-done'), sig='0' * 64)).status_code == 401
        assert (await hookcall(ev('unstarted', prev='st-done'), ts=int((time.time() - 120) * 1000))).status_code == 401
        assert (await finding(med))['status'] == 'fixed'
        # reopened in Linear → open in the Console, no echo back to Linear
        r = await hookcall(ev('unstarted', prev='st-done', actor='Dana'))
        assert r.status_code == 200
        f = await finding(med)
        assert f['status'] == 'open' and f['status_by'] == 'Linear: Dana'
        await W.app.state.deliver_outbox()
        assert len(W.linear_calls) == calls, 'a change that came from Linear is not sent back'
        # moving inside a group does nothing
        r = await hookcall(ev('started', prev='st-todo'))
        assert (await finding(med))['status'] == 'open' and (await finding(med))['status_at'] == f['status_at']
        # closed in Linear by a person → fixed, waiting for the next run
        await hookcall(ev('completed', prev='st-prog', actor='Dana'))
        f = await finding(med)
        assert f['status'] == 'fixed' and 'Closed in Linear by Dana (ENG-401); the next run confirms' == f['status_note']
        # canceled in Linear → accepted
        await hookcall(ev('canceled', prev='st-done'))
        f = await finding(med)
        assert f['status'] == 'accepted' and 'Canceled in Linear by Dana' in f['status_note']
        # an update with no state change (title edit) does nothing
        await hookcall(ev('unstarted', prev=None))
        assert (await finding(med))['status'] == 'accepted'
        # a queued Console move older than a person's change in Linear is dropped
        await one.put(f'/api/findings/{med}/status', json={'status': 'fixed', 'note': ''})
        await hookcall(ev('unstarted', prev='st-cancel'))
        calls = len(W.linear_calls)
        await W.app.state.deliver_outbox()
        assert len(W.linear_calls) == calls, 'superseded by the later change in Linear'
        with W.db() as c:
            assert c.execute("SELECT error FROM integration_outbox WHERE event='set_state' ORDER BY id DESC LIMIT 1").fetchone()['error'] == 'Superseded by a change in Linear'
        assert (await finding(med))['status'] == 'open'
        # a webhook for this issue on another workspace's URL is ignored
        r = await hookcall(ev('completed', prev='st-todo'), ws=W.B)
        assert r.status_code in (200, 401) and (await finding(med))['status'] == 'open'
        # Issue deleted in Linear → unlinked, never auto-created again; the button still offers a new one
        r = await hookcall(ev('unstarted', action='remove', prev=None))
        assert r.status_code == 200
        f = await finding(med)
        assert f['linear'] is None and f['linear_available'] is True
        with W.db() as c:
            assert c.execute("SELECT unlinked FROM finding_links WHERE finding_id=?", (med,)).fetchone()['unlinked'] is True
        W.linear_fail = 401
        r = await one.post(f'/api/findings/{med}/linear')
        assert r.status_code == 422
        with W.db() as c:
            assert c.execute("SELECT unlinked FROM finding_links WHERE finding_id=?", (med,)).fetchone()['unlinked'] is True, 'a failed button keeps the never-again record'
        W.linear_fail = None
        r = await one.post(f'/api/findings/{med}/linear')
        assert r.status_code == 200 and r.json()['linear']['key'] not in (None, 'ENG-401'), 'a person can link a new issue'

        # Linear unavailable on the button: queued, created when it's back
        W.linear_fail = 503
        r = await one.post(f'/api/findings/{low}/linear')
        assert r.status_code == 202 and 'when Linear is back' in r.json()['detail']
        W.linear_fail = None
        await W.app.state.deliver_outbox(time.time() + 120)
        f = await finding(low)
        assert f['linear']['key'].startswith('ENG-') and [c for c in W.linear_calls if c[0] == 'issueCreate'][-1][1]['input']['priority'] == 4
        # Linear unavailable when a person marks it fixed; a move inside the open group in Linear changes nothing
        with W.db() as c:
            low_issue = c.execute("SELECT issue_id FROM finding_links WHERE finding_id=?", (low,)).fetchone()['issue_id']
        W.linear_fail = 503
        await one.put(f'/api/findings/{low}/status', json={'status': 'fixed', 'note': 'patched'})
        await W.app.state.deliver_outbox()
        r = await hookcall(ev('started', prev='st-todo', issue=low_issue))
        f = await finding(low)
        assert f['status'] == 'fixed' and f['status_note'] == 'patched', f['status']
        with W.db() as c:
            assert c.execute("SELECT done_at FROM integration_outbox WHERE event='set_state' ORDER BY id DESC LIMIT 1").fetchone()['done_at'] is None
        W.linear_fail = None
        await W.app.state.deliver_outbox(time.time() + 120)
        assert [c for c in W.linear_calls if c[0] == 'issueUpdate'][-1][1] == {'id': low_issue, 'input': {'stateId': 'st-done'}}
        await hookcall(ev('completed', prev='st-prog', issue=low_issue))
        f = await finding(low)
        assert f['status'] == 'fixed' and f['status_note'] == 'patched', 'its own echo changes nothing'
        # disconnected: the key stays visible but isn't synced, and status changes don't promise a move
        assert (await one.delete('/api/integrations/linear')).status_code == 200
        f = await finding(low)
        assert f['linear']['key'].startswith('ENG-') and f['linear']['synced'] is False and f['linear_available'] is False
        calls = len(W.linear_calls)
        await one.put(f'/api/findings/{low}/status', json={'status': 'fixed', 'note': ''})
        await W.app.state.deliver_outbox(time.time() + 300)
        assert len(W.linear_calls) == calls
    print('Passed: Linear two-way status with verified webhooks, echoes ignored, latest human change wins; Create Linear issue button.')

asyncio.run(main())
