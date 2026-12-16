"""0.24.0: with a "runs" key Claude starts and stops assessments and keeps schedules, inside its weekly limit. A start never
pays twice: not for a repeated call, a lost answer or two calls at once. Schedules under the key count towards the limit,
leave it when a person takes them over, and stop when the key loses its access."""
import asyncio, json, pathlib, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from tests.schedule_fixture import world

KEYS = '/api/integrations/mcp/keys'
DAY = 86400


async def main():
    async with world() as W:
        one, two, anon = W.one, W.two, W.anon
        runs = {'level': 'runs', 'weekly_limit': 2, 'authorized': True}
        r = (await one.post(KEYS, json={'name': 'Runner'} | runs)).json()
        key, kid = r['key'], r['integrations']['mcp']['keys'][0]['id']
        await one.put('/api/integrations/slack', json={'url': 'https://hooks.slack.com/services/T0/B0/x', 'channel_label': '#s'})

        async def call(tool, /, **args):
            r = await anon.post('/mcp', headers={'Authorization': 'Bearer ' + key}, json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': tool, 'arguments': args}})
            res = r.json()['result']
            return None if res['isError'] else res['structuredContent'], res['content'][0]['text']

        async def ok(tool, /, **args):
            data, text = await call(tool, **args)
            assert data is not None, text
            return data

        async def no(tool, /, *words, **args):
            data, text = await call(tool, **args)
            assert data is None and all(w in text for w in words), (data, text)

        async def mine():
            return next(k for k in (await one.get('/api/integrations')).json()['mcp']['keys'] if k['id'] == kid)

        async def sched(sid):
            return next(s for s in (await one.get(f'/api/environments/{W.env}/schedules')).json() if s['id'] == sid)

        def end(job, **kw):
            W.jobs[job] |= {'status': 'completed', 'started': time.time() - 60, 'ended': time.time(), 'cost_usd': .1, 'input_tokens': 10, 'output_tokens': 1} | kw

        async def slack():
            W.slack_posts.clear(); await W.app.state.deliver_outbox()
            return json.dumps(W.slack_posts, ensure_ascii=False)
        start = {'environment_id': W.env, 'plan_id': W.quick}
        await slack()

        # --- starting ---
        a = await ok('start_assessment', **start)
        job = a['assessment']['id']
        assert a['link'].endswith('/app/assessments/' + job) and a['assessment']['budget_usd'] == .5 and a['weekly']['left_usd'] == 1.5, a
        sent = W.sent[-1]
        assert sent['operator'] == 'one' and sent['scan']['targets'] == ['http://localhost/', 'http://admin.localhost/'] and len(sent['persona_bundle']) == 1 and sent['request_id']
        text = await slack()
        assert 'Claude started the assessment Shop · Dev' in text and '$0.50' in text, text
        item = (await one.get('/api/jobs/' + job)).json()
        assert item['trigger']['kind'] == 'claude' and item['trigger']['runs_as'] == 'Alex' and item['environment']['name'] == 'Dev'
        assert (await one.get('/api/applications')).json()[0]['environments'][0]['last_run'] is None, "a person's last choices stay"
        await no('start_assessment', 'already', job, **start)
        assert len(W.sent) == 1
        await no('start_assessment', 'repository', environment_id=W.env2, plan_id=W.repo)
        await no('start_assessment', 'not found', environment_id='f' * 32, plan_id=W.quick)
        await no('start_assessment', 'not found', environment_id=W.env2, plan_id=W.other_plan)
        await no('start_assessment', "target", environment_id=W.env2, plan_id=W.quick, targets=['http://localhost/'])
        await no('start_assessment', 'Personas', environment_id=W.env2, plan_id=W.quick, persona_ids=[W.persona])
        assert (await mine())['used'] == .5, 'a refused start gives its reservation back'

        # --- following and stopping ---
        W.jobs[job] |= {'status': 'running', 'started': time.time() - 60, 'usage': {'cost_usd': .2}}
        W.progress[job] = {'live': True, 'phase': 'running', 'steps': [{'at': 1}], 'agents': [{'name': 'a'}], 'findings': {'critical': 0, 'high': 2, 'medium': 0, 'low': 1, 'info': 0}}
        g = (await ok('get_assessment', assessment_id=job))['assessment']
        assert (g['status'], g['spent_usd'], g['budget_usd'], g['findings'], g['source']) == ('running', .2, .5, {'high': 2, 'low': 1}, 'claude'), g
        manual = (await two.post(f'/api/environments/{W.env2}/run', json={'plan_id': W.quick})).json()['id']
        await no('stop_assessment', 'this key', assessment_id=manual)
        await no('start_assessment', 'already', environment_id=W.env2, plan_id=W.quick)
        await ok('stop_assessment', assessment_id=job)
        assert W.cancelled == [job] and 'Claude stopped the assessment Shop · Dev' in await slack()
        note = (await call('stop_assessment', assessment_id=job))[0]
        assert 'already' in note['note'] and W.cancelled == [job]
        end(job, status='cancelled'); end(manual)
        await W.app.state.settle_mcp()
        assert (await mine())['used'] == .1

        # --- a lost answer ---
        W.lose = 'after'; n = len(W.sent)
        await no('start_assessment', 'again', **start)
        W.lose = None
        a = await ok('start_assessment', **start)
        job = a['assessment']['id']
        assert len(W.sent) == n + 1 and (await mine())['used'] == .6, 'the retry gets the job that was queued'
        assert (await one.get('/api/jobs/' + job)).json()['trigger']['kind'] == 'claude'
        end(job); await W.app.state.settle_mcp()
        W.lose = 'after'; await no('start_assessment', 'again', **start); W.lose = None
        job = list(W.jobs)[-1]
        await W.app.state.settle_mcp()
        item = (await one.get('/api/jobs/' + job)).json()
        assert item['trigger']['kind'] == 'claude' and item['personas'], 'nobody retries: the minute loop links the run'
        end(job); await W.app.state.settle_mcp()
        W.lose = 'before'; await no('start_assessment', 'again', **start); W.lose = None
        await no('start_assessment', 'confirmed', environment_id=W.env, plan_id=W.deep)
        assert (await mine())['used'] == .8
        await W.app.state.settle_mcp(); assert (await mine())['used'] == .8, 'it may still arrive'
        await W.app.state.settle_mcp(now=time.time() + 601); assert round((await mine())['used'], 2) == .3, 'it never arrived'
        W.fail_post = 429; await no('start_assessment', 'paused', **start); W.fail_post = None
        assert round((await mine())['used'], 2) == .3

        # --- two at once ---
        n = len(W.sent); await slack()
        out = await asyncio.gather(*(call('start_assessment', **start) for _ in range(4)))
        assert len(W.sent) == n + 1 and any(d for d, _ in out), out
        assert sum('Claude started' in json.dumps(p) for p in json.loads(await slack())) == 1, 'one start, one line'
        end(list(W.jobs)[-1]); await W.app.state.settle_mcp()
        await no('start_assessment', 'never fits', environment_id=W.env, plan_id=W.deep)
        with W.db() as db: db.execute("UPDATE mcp_runs SET active=FALSE, cost_usd=1.7 WHERE request_id=(SELECT request_id FROM mcp_runs ORDER BY at DESC LIMIT 1)")
        await no('start_assessment', 'of the weekly $2.00 is left', 'Enough frees up on', **start)
        with W.db() as db: db.execute('DELETE FROM mcp_runs')

        # --- schedules ---
        new = {'environment_id': W.env, 'name': 'Twice a week', 'plan_id': W.quick, 'days': ['sunday', 'wednesday'], 'time': '07:00', 'timezone': 'Europe/Amsterdam'}
        await no('save_schedule', 'days', **{k: v for k, v in new.items() if k != 'days'})
        await no('save_schedule', 'repository', **new | {'plan_id': W.repo})
        await no('save_schedule', 'timezone', **new | {'timezone': 'Mars/Base'})
        s = await ok('save_schedule', **new)
        sid = s['schedule']['id']
        row = await sched(sid)
        assert (row['owner'], row['cadence'], row['days'], row['enabled'], row['claude_key']) == ('one', 'weekly', [2, 6], True, 'Runner') and row['can_edit'], row
        assert row['targets'] == ['http://localhost/', 'http://admin.localhost/'] and row['persona_ids'] == [W.persona]
        assert (await mine())['schedules'] == ['Twice a week'] and 'Claude created the schedule Twice a week' in await slack()
        await ok('save_schedule', schedule_id=sid, days=list('monday tuesday wednesday thursday friday saturday sunday'.split()))
        row = await sched(sid)
        assert row['cadence'] == 'daily' and row['name'] == 'Twice a week' and row['time_of_day'] == '07:00'
        ch = (await one.get('/api/integrations/mcp/changes')).json()[0]
        assert ch['action'] == 'changed' and ch['changes'][0]['field'] == 'When' and 'Wednesday' in ch['changes'][0]['old'] and 'Every day' in ch['changes'][0]['new'], ch
        assert (await ok('save_schedule', schedule_id=sid, time='07:00'))['saved'] == 'unchanged'

        async def tick(s=sid, at=None):
            with W.db() as db: db.execute('UPDATE schedules SET next_run=1 WHERE id=?', (s,))
            return (await W.app.state.run_due_schedules(at))[0]
        out = await tick()
        assert out['outcome'] == 'started' and (await one.get('/api/jobs/' + out['job_id'])).json()['trigger']['kind'] == 'schedule'
        assert (await mine())['used'] == .5, 'a run of a schedule under the key counts'
        await no('start_assessment', 'already', **start)
        end(out['job_id'], cost_usd=1.6); await W.app.state.settle_mcp()
        assert (await mine())['used'] == .5, 'never more than its own budget'
        with W.db() as db: db.execute('UPDATE mcp_runs SET active=FALSE, cost_usd=1.8')
        await slack(); out = await tick()
        row = await sched(sid)
        assert out['outcome'] == 'skipped' and row['enabled'] and row['next_run'] and 'weekly' in row['last_status'], (out, row)
        assert 'skipped' in await slack()
        with W.db() as db: db.execute('DELETE FROM mcp_runs')
        W.lose = 'after'; out = await tick(); W.lose = None
        assert out['outcome'] == 'retry'
        await W.app.state.settle_mcp()
        row, lost = await sched(sid), list(W.jobs)[-1]
        assert row['last_job'] == lost and row['last_status'] is None and (await one.get('/api/jobs/' + lost)).json()['trigger']['schedule_name'] == 'Twice a week'
        await ok('stop_assessment', assessment_id=lost)

        # who turns it on again
        await ok('turn_off_schedule', schedule_id=sid)
        await ok('turn_on_schedule', schedule_id=sid)
        assert (await sched(sid))['enabled']
        assert 'already on' in (await ok('turn_on_schedule', schedule_id=sid))['note']
        await two.post(f'/api/schedules/{sid}/off')
        await no('turn_on_schedule', 'Alex', schedule_id=sid)
        await ok('turn_off_schedule', schedule_id=sid)
        await no('turn_on_schedule', 'Alex', schedule_id=sid)
        await ok('save_schedule', schedule_id=sid, name='Nightly')
        assert not (await sched(sid))['enabled'], 'saving does not turn it on'
        await no('turn_on_schedule', 'Alex', schedule_id=sid)
        await one.post(f'/api/schedules/{sid}/resume')
        row = await sched(sid)
        assert row['enabled'] and row['claude_key'] is None and (await mine())['schedules'] == [], 'a person takes it over'

        # plan edits
        sam = (await two.post(f'/api/environments/{W.env}/schedules', json=W.rule(name='Sam'))).json()['id']
        ci = (await one.post(f'/api/environments/{W.env}/schedules', json=W.rule(name='Build', cadence='ci', days=[]))).json()['id']
        tok = (await one.post(f'/api/environments/{W.env}/schedules', json=W.rule(name='Token'))).json()['id']
        await one.post(f'/api/schedules/{tok}/token')
        out = await ok('save_plan', plan_id=W.quick, instructions='Look at invoices')
        assert [x['name'] for x in out['schedules_going_on']] == ['Nightly'] and [x['name'] for x in out['schedules_to_review']] == ['Build', 'Sam', 'Token'], out
        assert (await sched(sid))['claude_key'] == 'Runner'
        assert (await tick())['outcome'] == 'started'
        end(list(W.jobs)[-1])
        assert (await tick(sam))['outcome'] == 'paused'
        await no('save_schedule', 'Sam', schedule_id=sam, name='Taken')
        await no('turn_on_schedule', 'Sam', schedule_id=sam)
        for s in (ci, tok):
            await no('save_schedule', 'CI', schedule_id=s, name='Taken')
        await ok('turn_off_schedule', schedule_id=ci)
        await no('turn_on_schedule', 'CI', schedule_id=ci)

        cfg = lambda **kw: {'name': 'Quick', 'run_config': {'goal': 'full', 'mode': 'quick', 'budget_usd': .5, 'timeout_minutes': 30, 'max_turns': 300, 'skills': [], 'instructions': 'Sam was here'} | kw}
        assert (await two.put('/api/plans/' + W.quick, json=cfg())).status_code == 200
        out = await ok('save_plan', plan_id=W.quick, instructions='And now Claude')
        assert 'Nightly' in [x['name'] for x in out['schedules_to_review']] and not out.get('schedules_going_on'), "Claude's edit doesn't accept a colleague's"
        await no('save_schedule', 'review', schedule_id=sid, name='Nightly 2')
        out = await tick(); assert out['outcome'] == 'paused', out
        await no('turn_on_schedule', 'Alex', schedule_id=sid)
        await one.post(f'/api/schedules/{sid}/resume')

        # an edit by this key that paused one: it may turn it on
        with W.db() as db: db.execute("UPDATE mcp_keys SET level='setup' WHERE id=?", (kid,))
        await ok('save_plan', plan_id=W.quick, instructions='Setup level')
        assert (await tick())['outcome'] == 'paused'
        with W.db() as db: db.execute("UPDATE mcp_keys SET level='runs' WHERE id=?", (kid,))
        await ok('turn_on_schedule', schedule_id=sid)
        assert (await sched(sid))['enabled'] and (await sched(sid))['claude_key'] == 'Runner'
        await one.post(f'/api/schedules/{sid}/token')
        assert (await sched(sid))['claude_key'] is None, 'a CI token takes it away from the key'
        await one.delete(f'/api/schedules/{sid}/token')

        # --- other people's and other workspaces' ---
        await no('save_schedule', 'application', schedule_id=sid, environment_id=W.env2)
        await no('get_assessment', 'No such', assessment_id='f' * 32)

        # --- quiet end in Slack, like a scheduled run ---
        with W.db() as db:
            db.execute('DELETE FROM mcp_runs'); db.execute('DELETE FROM integration_outbox')
            for j in W.jobs: db.execute("INSERT INTO run_notices VALUES (?,'slack','default','noticed',1) ON CONFLICT DO NOTHING", (j,))
        for j in list(W.jobs): end(j)
        job = (await ok('start_assessment', **start))['assessment']['id']
        end(job, ended=time.time() - 700)
        await W.app.state.notice_runs()
        text = await slack()
        assert 'nothing new' in text and 'started by Claude (key of Alex)' in text, text

        # --- the key loses its access ---
        await ok('save_schedule', schedule_id=sid, name='Nightly 3')
        job = (await ok('start_assessment', **start))['assessment']['id']
        assert (await mine())['running'] == 1
        r = (await two.put(f'{KEYS}/{kid}/access', json={'level': 'setup', 'stop_runs': True})).json()
        assert r['not_stopped'] == 0 and W.jobs[job]['status'] == 'cancelled'
        row = await sched(sid)
        assert not row['enabled'] and 'Runner' in row['last_status'] and row['claude_key'] is None, row
        assert (await one.put(f'{KEYS}/{kid}/access', json=runs)).status_code == 200
        await no('turn_on_schedule', 'Alex', schedule_id=sid)
        await one.post(f'/api/schedules/{sid}/resume')
        await ok('save_schedule', schedule_id=sid, name='Nightly 4')
        job = (await ok('start_assessment', **start))['assessment']['id']
        assert (await one.delete(f'{KEYS}/{kid}')).status_code == 200
        assert not (await sched(sid))['enabled'] and W.jobs[job]['status'] == 'queued', 'running ones finish unless asked'


asyncio.run(main())
print('Passed: Claude starts, follows and stops assessments and keeps schedules, inside its weekly limit and without paying twice.')
