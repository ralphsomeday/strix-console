"""0.24.0: with a "setup" key Claude creates and edits applications, environments and assessment plans, with the same rules
and messages as the UI (both call the same functions), changes only the fields it sends, and every change is kept with its
old and new value. It can't touch hosts, secrets, repository plans or another workspace."""
import asyncio, json, pathlib, subprocess, sys
R = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(R))
from tests.schedule_fixture import world


async def main():
    async with world() as W:
        one, two, anon = W.one, W.two, W.anon

        async def call(name, /, **args):
            r = await anon.post('/mcp', headers={'Authorization': 'Bearer ' + key}, json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': args}})
            assert r.status_code == 200, r.text
            res = r.json()['result']
            return None if res['isError'] else res['structuredContent'], res['content'][0]['text']

        async def ok(name, /, **args):
            data, text = await call(name, **args)
            assert data is not None, text
            return data

        async def no(tool_name, /, *words, **args):
            data, text = await call(tool_name, **args)
            assert data is None and all(w in text for w in words), (data, text)
        key = (await one.post('/api/integrations/mcp/keys', json={'name': 'Builder', 'level': 'setup'})).json()['key']
        await one.put('/api/integrations/slack', json={'url': 'https://hooks.slack.com/services/T0/B0/x', 'channel_label': '#s'})

        # --- reading ---
        S = await ok('get_setup')
        app = S['applications'][0]
        dev = next(e for e in app['environments'] if e['name'] == 'Dev')
        assert app['name'] == 'Shop' and dev['id'] == W.env and dev['targets'] == ['http://localhost/', 'http://admin.localhost/']
        assert dev['personas'] == [{'id': W.persona, 'name': 'customer-a', 'role': 'Customer'}], 'names and roles, never how to sign in'
        assert 'Pass-12345' not in json.dumps(S) and 'a@example.test' not in json.dumps(S)
        assert S['allowed_hosts'] == ['localhost', 'admin.localhost', 'b.localhost'] and S['skills_available'] == ['vulnerabilities/idor', 'vulnerabilities/xss']
        assert S['limits'] == {'budget_usd_per_assessment': 10.0, 'timeout_minutes': 240, 'max_steps': 500}
        plans = {p['name']: p for p in S['plans']}
        assert plans['Quick']['depth'] == 'quick' and plans['Quick']['instructions'] == 'Go' and plans['Repo']['people_only'], S['plans']

        # --- applications ---
        a = await ok('save_application', name='Customer portal', description='Where customers order')
        aid = a['application']['id']
        assert a['link'].endswith('/app/applications')
        listed = next(x for x in (await one.get('/api/applications')).json() if x['id'] == aid)
        assert listed['name'] == 'Customer portal'
        await no('save_application', 'already exists', name='customer PORTAL')
        await no('save_application', 'name', description='x')
        await no('save_application', 'too long', name='x' * 61)
        await no('save_application', 'name', name='   ')
        await ok('save_application', application_id=aid, description='Orders and invoices')
        listed = next(x for x in (await one.get('/api/applications')).json() if x['id'] == aid)
        assert (listed['name'], listed['description']) == ('Customer portal', 'Orders and invoices'), 'only what was sent changes'

        # --- environments ---
        e = (await ok('save_environment', application_id=aid, name='Staging', targets=['http://b.localhost/']))['environment']
        await no('save_environment', 'outside the workspace scope', application_id=aid, name='Evil', targets=['https://evil.example/'])
        await no('save_environment', 'outside the workspace scope', environment_id=e['id'], targets=['https://evil.example/'])
        await no('save_environment', 'targets', application_id=aid, name='None')
        await ok('save_environment', environment_id=e['id'], name='Acceptance')
        listed = next(x for x in (await one.get('/api/applications')).json() if x['id'] == aid)['environments'][0]
        assert (listed['name'], listed['targets']) == ('Acceptance', ['http://b.localhost/'])

        # --- plans ---
        p = (await ok('save_plan', name='Access control', goal='roles', budget_usd=3))['plan']
        saved = next(x for x in (await one.get('/api/plans')).json() if x['id'] == p['id'])['run_config']
        assert (saved['mode'], saved['timeout_minutes'], saved['max_turns'], saved['budget_usd'], saved['goal']) == ('deep', 90, 500, 3, 'roles'), saved
        assert 'access control' in saved['instructions'] and 'Rules of engagement' in saved['instructions'] and len(saved['skills']) == 5, 'starts like the same goal in the UI'
        await ok('save_plan', plan_id=p['id'], instructions='Only look at invoices.')
        saved2 = next(x for x in (await one.get('/api/plans')).json() if x['id'] == p['id'])['run_config']
        assert saved2['instructions'].startswith('Only look at invoices.') and 'Rules of engagement' in saved2['instructions'], 'the rules stay'
        assert {k: v for k, v in saved2.items() if k != 'instructions'} == {k: v for k, v in saved.items() if k != 'instructions'}
        await no('save_plan', '$10.00', plan_id=p['id'], budget_usd=11)
        await no('save_plan', '240', plan_id=p['id'], timeout_minutes=999)
        await no('save_plan', 'Skills', plan_id=p['id'], skills=['Not A Skill'])
        await no('save_plan', 'skill', plan_id=p['id'], skills=['vulnerabilities/unknown'])
        await no('save_plan', 'goal', name='X', goal='world-domination')
        await no('save_plan', 'already exists', name='quick')
        await no('save_plan', 'repository', plan_id=W.repo, budget_usd=1)
        await no('save_plan', 'Unknown argument', plan_id=p['id'], repository='https://github.com/acme/shop')
        long = (await ok('save_plan', name='Long', instructions='x' * 7000))['plan']['id']
        with W.db() as c:
            c.execute("UPDATE assessment_plans SET config=config || jsonb_build_object('instructions', repeat('y', 45000)) WHERE id=?", (W.deep,))
        S = await ok('get_setup')
        assert all(x.get('instructions_cut') for x in S['plans'] if x['id'] in (long, W.deep)), 'long texts are marked as cut'
        S = await ok('get_setup', plan_id=long)
        mine = next(x for x in S['plans'] if x['id'] == long)
        assert mine['instructions'].startswith('x' * 7000) and 'instructions_cut' not in mine
        with W.db() as c: c.execute("UPDATE assessment_plans SET config=config || '{\"instructions\": \"Go\"}' WHERE id=?", (W.deep,))

        # --- schedules: off only ---
        sid = (await two.post(f'/api/environments/{W.env}/schedules', json=W.rule(name='Nightly'))).json()['id']
        await ok('turn_off_schedule', schedule_id=sid)
        row = (await one.get(f'/api/environments/{W.env}/schedules')).json()[0]
        assert not row['enabled'] and 'Claude (key of Alex)' in row['last_status'], row
        await W.app.state.deliver_outbox()
        assert 'Claude turned off the schedule Nightly' in json.dumps(W.slack_posts[-1]), W.slack_posts
        n = len(W.slack_posts)
        data = await ok('turn_off_schedule', schedule_id=sid)
        await W.app.state.deliver_outbox()
        assert 'already off' in data['note'] and len(W.slack_posts) == n

        # a plan edit by a setup key pauses schedules as a person's does, and says which
        await two.post(f'/api/schedules/{sid}/resume')
        data = await ok('save_plan', plan_id=W.quick, instructions='Changed by Claude')
        assert data['schedules_to_review'] == [{'id': sid, 'name': 'Nightly', 'owner': 'Sam'}], data
        with W.db() as c: c.execute("UPDATE schedules SET next_run=1 WHERE id=?", (sid,))
        out = await W.app.state.run_due_schedules()
        assert out[0]['outcome'] == 'paused' and out[0]['detail'].startswith('Plan changed by Claude (key of Alex)'), out

        # --- one workspace only: elsewhere reads as missing ---
        theirs = (await one.post('/api/applications', headers={'X-Workspace': W.B}, json={'name': 'Other'})).json()['id']
        await one.put(f'/api/workspaces/{W.B}', json={'name': 'Project B', 'description': '', 'allowed_hosts': ['localhost']})
        env = (await one.post(f'/api/applications/{theirs}/environments', headers={'X-Workspace': W.B}, json={'name': 'E', 'targets': ['http://localhost/']})).json()['id']
        for tool, arg, real in (('save_application', 'application_id', theirs), ('save_environment', 'environment_id', env), ('save_plan', 'plan_id', W.other_plan)):
            texts = [(await call(tool, name='Taken over', **{arg: i}))[1] for i in (real, 'f' * 32)]
            assert texts[0] == texts[1] and 'not found' in texts[0].lower(), texts
        await no('save_environment', 'not found', application_id=theirs, name='E2', targets=['http://localhost/'])
        assert 'Other' not in json.dumps(await ok('get_setup'))

        # --- what changed, for people ---
        r = (await two.get('/api/integrations/mcp/changes')).json()
        assert len(r) == 9 and r[0]['at'] >= r[-1]['at'], [(x['action'], x['kind'], x['name']) for x in r]
        x = next(x for x in r if x['kind'] == 'application' and x['action'] == 'changed')
        assert x['key_name'] == 'Builder' and x['changes'] == [{'field': 'Description', 'old': 'Where customers order', 'new': 'Orders and invoices'}] and x['link'] == '/app/applications'
        x = next(x for x in r if x['kind'] == 'plan' and x['name'] == 'Access control' and x['action'] == 'changed')
        assert [c['field'] for c in x['changes']] == ['Instructions'] and 'access control' in x['changes'][0]['old'], 'a person can put it back'
        assert (await one.get('/api/integrations/mcp/changes', headers={'X-Workspace': W.B})).json() == []
        assert (await anon.get('/api/integrations/mcp/changes')).status_code == 401


asyncio.run(main())
# The goal texts are the UI's.
from app.goals import GOALS, SAFETY
ui = (R / 'frontend/src/main.jsx').read_text()
js = ui[ui.index('const V=n=>'):ui.index('const starter=')] + ui[ui.index('const SAFETY='):].split('\n')[0] + '\nconsole.log(JSON.stringify([GOALS,SAFETY]))'
goals, safety = json.loads(subprocess.run(['node', '-e', js], capture_output=True, text=True, check=True).stdout)
assert safety == SAFETY and [g['id'] for g in goals] == list(GOALS)
for g in goals:
    mine = GOALS[g['id']]
    assert (mine['title'], mine['mode'], mine['skills'], mine['instructions']) == (g['title'], g['mode'], g['skills'], g['instructions']), g['id']
    assert (mine['minutes'], mine['turns']) == (g['minutes'] or 60, g.get('turns') or 500), g['id']
print('Passed: Claude sets up applications, environments and plans with the UI\'s rules, one workspace only, with old and new values kept.')
