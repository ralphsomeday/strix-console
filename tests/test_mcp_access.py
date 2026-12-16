"""0.24.0: what an access key may do is its level, chosen by a person: findings (as in 0.23.0), setup, or runs with a
weekly spending limit. Only its maker raises it, anyone in the workspace lowers it, and one key per workspace can spend."""
import asyncio, json, pathlib, sys, threading, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from tests.schedule_fixture import world

FINDINGS = {'list_assessments', 'get_report', 'list_findings', 'get_finding', 'update_findings'}
SETUP = FINDINGS | {'get_setup', 'save_application', 'save_environment', 'save_plan', 'turn_off_schedule'}
RUNS = SETUP | {'save_schedule', 'turn_on_schedule', 'start_assessment', 'get_assessment', 'stop_assessment'}
DAY = 86400


async def main():
    async with world() as W:
        one, two, anon = W.one, W.two, W.anon

        async def rpc(method, params, key):
            return await anon.post('/mcp', headers={'Authorization': 'Bearer ' + key}, json={'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params})

        async def tools(key):
            return {t['name'] for t in (await rpc('tools/list', {}, key)).json()['result']['tools']}

        async def keys(client=one, **kw):
            return {k['name']: k for k in (await client.get('/api/integrations', **kw)).json()['mcp']['keys']}
        KEYS = '/api/integrations/mcp/keys'

        # --- creating ---
        a = (await one.post(KEYS, json={'name': 'A'})).json()['key']
        assert (await keys())['A']['level'] == 'findings' and await tools(a) == FINDINGS, 'the default is what 0.23.0 did'
        b = (await one.post(KEYS, json={'name': 'B', 'level': 'setup'})).json()['key']
        assert await tools(b) == SETUP
        for body, why in (({'weekly_limit': 10}, 'allowed'), ({'authorized': True}, 'limit'), ({'weekly_limit': 0, 'authorized': True}, None)):
            r = await one.post(KEYS, json={'name': 'C', 'level': 'runs'} | body)
            assert r.status_code == 422 and (not why or why in r.text), r.text
        assert (await one.post(KEYS, json={'name': 'C', 'level': 'everything'})).status_code == 422
        r = await one.post(KEYS, json={'name': 'C', 'level': 'runs', 'weekly_limit': 10, 'authorized': True})
        c = r.json()['key']
        assert await tools(c) == RUNS
        k = (await keys())['C']
        assert (k['level'], k['weekly_limit'], k['used'], k['created_by']) == ('runs', 10, 0, 'one'), k
        r = await one.post(KEYS, json={'name': 'D', 'level': 'runs', 'weekly_limit': 10, 'authorized': True})
        assert r.status_code == 409 and 'C' in r.json()['detail'], 'one key per workspace can spend'
        r = await one.post(KEYS, headers={'X-Workspace': W.B}, json={'name': 'D', 'level': 'runs', 'weekly_limit': 10, 'authorized': True})
        assert r.status_code == 200, 'another workspace has its own'

        # --- above the level ---
        for key, tool in ((a, 'save_plan'), (b, 'start_assessment')):
            r = (await rpc('tools/call', {'name': tool, 'arguments': {}}, key)).json()['result']
            assert r['isError'] and 'level' in r['content'][0]['text'] and 'Change access' in r['content'][0]['text'], r
        assert (await rpc('tools/call', {'name': 'delete_everything', 'arguments': {}}, c)).json()['error']['code'] == -32602
        for key, word in ((a, 'save_plan'), (b, 'start_assessment')):
            assert word not in (await rpc('initialize', {}, key)).json()['result']['instructions'], 'it only hears about what it can do'
        assert 'start_assessment' in (await rpc('initialize', {}, c)).json()['result']['instructions']

        # --- changing ---
        ids = {n: k['id'] for n, k in (await keys()).items()}
        put = lambda cl, n, **kw: cl.put(f'{KEYS}/{ids[n]}/access', json=kw)
        r = await put(two, 'A', level='setup')
        assert r.status_code == 403 and 'Alex' in r.json()['detail'], 'only its maker raises a key'
        assert (await put(two, 'C', level='runs', weekly_limit=20, authorized=True)).status_code == 403, 'nor the limit'
        assert (await put(two, 'C', level='runs', weekly_limit=8)).status_code == 200, 'anyone may lower the limit'
        assert (await put(one, 'C', level='runs', weekly_limit=12)).status_code == 200, 'its maker raises it again'
        assert (await put(one, 'B', level='runs', weekly_limit=5, authorized=True)).status_code == 409
        assert (await put(two, 'C', level='findings')).status_code == 200 and await tools(c) == FINDINGS
        assert (await keys())['C']['weekly_limit'] is None
        assert (await put(one, 'B', level='runs', weekly_limit=5)).status_code == 422, 'raising asks for the confirmation again'
        assert (await put(one, 'B', level='runs', weekly_limit=5, authorized=True)).status_code == 200 and await tools(b) == RUNS
        assert (await one.put(f"{KEYS}/{ids['A']}/access", headers={'X-Workspace': W.B}, json={'level': 'setup'})).status_code == 404
        assert (await anon.put(f"{KEYS}/{ids['A']}/access", json={'level': 'setup'})).status_code == 401

        # --- the weekly limit on its own ---
        from app import mcp_spend as spend
        now = time.time()
        kid = ids['B']

        def take(budget, rid, at=now, env=W.env):
            with W.db() as db:
                return spend.reserve(db, kid, rid, budget, {'environment_id': env}, now=at)

        def used(at=now):
            with W.db() as db:
                return round(spend.used(db, kid, at), 2)
        take(2, 'r1'); assert used() == 2, 'a start counts its full budget'
        with W.db() as db:
            spend.started(db, 'r1', 'j1')
            spend.settle(db, 'r1', {'status': 'running', 'cost_usd': .4, 'input_tokens': 5}, now)
        assert used() == 2, 'also while it runs'
        assert used(now + 8 * DAY) == 2, 'and for as long as it runs'
        with W.db() as db: spend.settle(db, 'r1', {'status': 'completed', 'ended': now, 'started': now, 'cost_usd': .4, 'input_tokens': 5}, now)
        assert used() == .4
        with W.db() as db: spend.settle(db, 'r1', {'status': 'completed', 'ended': now, 'started': now, 'cost_usd': 3, 'input_tokens': 5}, now)
        assert used() == 2, 'money a person added in the Console does not count'
        for job, cost in (({'cost_usd': 0, 'input_tokens': 9000}, 2), ({'cost_usd': None}, 2), ({'cost_usd': 0, 'input_tokens': 0}, 0), ({'cost_usd': None, 'started': None}, 0)):
            with W.db() as db: spend.settle(db, 'r1', {'status': 'cancelled', 'ended': now, 'started': now} | job, now)
            assert used() == cost, (job, used())
        with W.db() as db: spend.settle(db, 'r1', {'status': 'completed', 'ended': now, 'started': now, 'cost_usd': 1, 'input_tokens': 5}, now + 700)
        with W.db() as db: assert not spend.unsettled(db, kid), 'ten minutes after the end the cost is final'
        assert used() == 1 and used(now + 7 * DAY + 1) == 0, 'rolling: after 7 days it no longer counts'
        take(3, 'r2', now + 60)
        try: take(1.5, 'r3', now + 120); raise AssertionError('over the limit')
        except spend.OverLimit as exc:
            assert '$1.00' in str(exc) and '$5.00' in str(exc) and time.strftime('%d %b', time.gmtime(now + 7 * DAY)) in str(exc), str(exc)
        try: take(6, 'r4', now); raise AssertionError('never fits')
        except spend.OverLimit as exc: assert 'never' in str(exc) or 'lower' in str(exc), str(exc)
        with W.db() as db: spend.release(db, 'r2', time.time() + 9e9)
        assert used() == 1, 'a refused start gives its reservation back'
        out = []

        def race(i):
            try: take(2.5, f'x{i}', env=W.env2); out.append('ok')
            except spend.OverLimit: out.append('over')
        ts = [threading.Thread(target=race, args=(i,)) for i in range(6)]
        [t.start() for t in ts]; [t.join() for t in ts]
        assert sorted(out) == ['ok'] + ['over'] * 5, out

        # --- a workspace goes, its records go ---
        other = (await one.post('/api/workspaces', json={'name': 'Gone'})).json()['id']
        with W.db() as db:
            db.execute("INSERT INTO mcp_runs (request_id, key_id, workspace_id, environment_id, at, budget_usd) VALUES ('g','k',?,'e',1,1)", (other,))
            db.execute("INSERT INTO mcp_changes (key_id, workspace_id, at, action, kind, object_id, name) VALUES ('k',?,1,'created','plan','p','P')", (other,))
        assert (await one.delete('/api/workspaces/' + other)).status_code == 200
        with W.db() as db:
            for t in ('mcp_runs', 'mcp_changes'):
                assert db.execute(f'SELECT count(*) AS n FROM {t} WHERE workspace_id=?', (other,)).fetchone()['n'] == 0


asyncio.run(main())
print('Passed: key levels, who may raise and lower them, one spending key per workspace, the weekly limit.')
