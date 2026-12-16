"""0.24.0: the ways around a key's weekly limit or an owner's review that a review found: an older Worker, a schedule saved
"unchanged" over a pending plan edit, a colleague's edit on top of Claude's own, a repeat right when its reservation expires."""
import asyncio, json, pathlib, sys, time
from unittest.mock import patch
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from tests.schedule_fixture import world
from app import integrations

KEYS = '/api/integrations/mcp/keys'


async def make(W, client, **body):
    r = (await client.post(KEYS, json=body)).json()

    async def call(tool, /, **args):
        x = await W.anon.post('/mcp', headers={'Authorization': 'Bearer ' + r['key']}, json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': tool, 'arguments': args}})
        res = x.json()['result']
        return not res['isError'], res.get('structuredContent'), res['content'][0]['text']
    return call, r['integrations']['mcp']['keys'][-1]['id']


async def used(W, kid):
    return next(k for k in (await W.one.get('/api/integrations')).json()['mcp']['keys'] if k['id'] == kid)['used']


async def schedule(W, **kw):
    return (await W.one.post(f'/api/environments/{W.env}/schedules', json=W.rule(**kw))).json()['id']


async def look(W, sid):
    return next(s for s in (await W.one.get(f'/api/environments/{W.env}/schedules')).json() if s['id'] == sid)

runs = lambda limit: {'level': 'runs', 'weekly_limit': limit, 'authorized': True}
week = lambda: time.time() + 8 * 86400


async def old_worker():
    async with world() as W:
        call, kid = await make(W, W.one, name='A', **runs(1))
        sid = await schedule(W); await call('save_schedule', schedule_id=sid, time='08:00')
        W.old_worker = True
        done, _, text = await call('start_assessment', environment_id=W.env, plan_id=W.quick)
        assert not done and 'Worker' in text and 'update' in text.lower(), text
        out = await W.app.state.run_due_schedules(now=week())
        assert out[0]['outcome'] == 'retry' and (await look(W, sid))['enabled'] and 'Worker' in (await look(W, sid))['last_status'], (out, await look(W, sid))
        assert not W.sent and await used(W, kid) == 0
        assert (await W.one.post(f'/api/environments/{W.env}/run', json={'plan_id': W.quick})).status_code == 202, 'people still start runs'


async def unchanged_save():
    async with world() as W:
        call, kid = await make(W, W.one, name='A', level='setup')
        sid = await schedule(W)
        assert (await call('save_plan', plan_id=W.quick, budget_usd=9))[0]
        assert (await W.one.put(f'{KEYS}/{kid}/access', json=runs(1))).status_code == 200
        done, data, text = await call('save_schedule', schedule_id=sid, name='Weekly Dev')
        assert done and data['saved'] == 'changed', data
        assert (await look(W, sid))['claude_key'] == 'A', 'accepting its own plan edit puts the schedule under the key'
        out = await W.app.state.run_due_schedules(now=week())
        assert out[0]['outcome'] == 'skipped' and not W.sent, (out, W.sent)
        # with nothing pending, an unchanged save still changes nothing
        other = await schedule(W, name='Second')
        assert (await call('save_schedule', schedule_id=other, name='Second'))[1]['saved'] == 'unchanged'
        assert (await look(W, other))['claude_key'] is None


async def colleague_edit():
    async with world() as W:
        mine, _ = await make(W, W.one, name='A', **runs(10)); theirs, _ = await make(W, W.two, name='B', level='setup')
        sid = await schedule(W)
        assert (await mine('turn_off_schedule', schedule_id=sid))[0] and (await mine('save_plan', plan_id=W.quick, depth='standard'))[0]
        assert (await theirs('save_plan', plan_id=W.quick, budget_usd=9))[0]
        for tool, args in (('turn_on_schedule', {}), ('save_schedule', {'time': '09:00'})):
            done, _, text = await mine(tool, schedule_id=sid, **args)
            assert not done and 'waits for review' in text, text


async def own_edit_then_save():
    async with world() as W:
        call, kid = await make(W, W.one, name='A', level='setup')
        sid = await schedule(W)
        await call('save_plan', plan_id=W.quick, depth='standard')
        assert (await W.app.state.run_due_schedules(now=week()))[0]['outcome'] == 'paused'
        await W.one.put(f'{KEYS}/{kid}/access', json=runs(1))
        assert (await call('save_schedule', schedule_id=sid, time='08:00'))[0]
        done, _, text = await call('turn_on_schedule', schedule_id=sid)
        assert done and (await look(W, sid))['enabled'], text


async def late_repeat():
    import app.web as web
    async with world() as W:
        call, kid = await make(W, W.one, name='A', **runs(1))
        start = {'environment_id': W.env, 'plan_id': W.quick}
        W.lose = 'before'; assert not (await call('start_assessment', **start))[0]; W.lose = None
        with W.db() as c: c.execute('UPDATE mcp_runs SET at=at-595')
        real = web.check_model

        async def slow(*a, **kw):  # the minute loop runs while the model is checked
            await W.app.state.settle_mcp(now=time.time() + 10)
            return await real(*a, **kw)
        with patch.object(web, 'check_model', slow):
            done, data, text = await call('start_assessment', **start)
        assert done and len(W.sent) == 1 and await used(W, kid) == .5, text
        assert (await W.one.get('/api/jobs/' + data['assessment']['id'])).json()['trigger']['kind'] == 'claude'


async def two_at_once():
    "The first of two identical starts is refused after the second took over its reservation: the second still counts."
    import app.web as web
    async with world() as W:
        call, kid = await make(W, W.one, name='A', **runs(1))
        start, waiting, go, real = {'environment_id': W.env, 'plan_id': W.quick}, asyncio.Event(), asyncio.Event(), web.check_model
        n = 0

        async def check(*a, **kw):
            nonlocal n
            n += 1
            if n == 1:
                waiting.set(); await go.wait()
                raise web.HTTPException(422, 'The model refused')
            go.set(); await asyncio.sleep(.2)
            return await real(*a, **kw)
        with patch.object(web, 'check_model', check):
            first = asyncio.create_task(call('start_assessment', **start)); await waiting.wait()
            second = await call('start_assessment', **start)
            assert not (await first)[0] and second[0], second
        assert await used(W, kid) == .5


async def paused_worker():
    async with world() as W:
        call, kid = await make(W, W.one, name='A', **runs(1))
        W.fail_post = 503
        done, _, text = await call('start_assessment', environment_id=W.env, plan_id=W.quick)
        assert not done and 'paused' in text and 'again with the same' not in text, text
        assert await used(W, kid) == 0, 'a clear refusal holds no budget'


async def removed_target():
    async with world() as W:
        call, _ = await make(W, W.one, name='A', level='setup')
        await schedule(W, name='Uses it')
        done, _, text = await call('save_environment', environment_id=W.env, targets=['http://admin.localhost/'])
        assert done and 'Uses it' in text and 'pause' in text, text


async def main():
    for f in (old_worker, unchanged_save, colleague_edit, own_edit_then_save, late_repeat, two_at_once, paused_worker, removed_target):
        try: await f()
        except Exception as e:
            if '--all' not in sys.argv: raise
            print('FAIL', f.__name__, type(e).__name__, str(e)[:200])
    bad = '<!channel> & <http://evil|x>'
    ctx = {'application': bad, 'environment': 'Dev', 'source': 'schedule ' + bad}
    for m in (integrations.slack_schedule_skipped(bad, bad, 'http://l'), integrations.slack_schedule_paused(bad, bad, 'http://l'), integrations.slack_run_quiet(ctx, 1, 'http://l'),
              integrations.slack_run_failed(ctx, bad, 'http://l'), integrations.slack_run_new(ctx, [{'severity': 'high', 'title': bad}], None, 'http://l')):
        assert '<!channel>' not in json.dumps(m) and '<http://evil' not in json.dumps(m), m

asyncio.run(main())
print("Passed: no way around a key's weekly limit or an owner's review.")
