"""0.16.0: the Console's loop notices finished runs once, posts to Slack, opens Linear issues (5 per run at most) and
delivers its queue with retries."""
import asyncio, json, sys, pathlib, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from tests.schedule_fixture import world, CFG
SLACK = 'https://hooks.slack.com/services/T0/B0/x'


def F(i, sev='high', **kw):
    return {'id': f'vuln-{i}', 'title': f'Finding {i}', 'severity': sev, 'endpoint': f'/api/e{i}', 'method': 'GET',
            'target': 'http://localhost/', 'description': 'desc', 'impact': 'impact', 'poc_script_code': 'curl SECRET-POC'} | kw


async def main():
    async with world(INTEGRATIONS_PUBLIC_URL='https://console.example.test') as W:
        one = W.one
        notice, deliver = W.app.state.notice_runs, W.app.state.deliver_outbox
        clock = [time.time()]

        async def run(findings, status='completed', schedule=None, **job):
            """Start a run of Dev (manually or from a schedule), finish it and publish its findings artifact."""
            if schedule:
                with W.db() as c:
                    c.execute("UPDATE schedules SET next_run=? WHERE id=?", (clock[0] - 1, schedule))
                await W.app.state.run_due_schedules(clock[0])
                with W.db() as c:
                    jid = c.execute("SELECT last_job FROM schedules WHERE id=?", (schedule,)).fetchone()['last_job']
            else:
                r = await one.post(f'/api/environments/{W.env}/run', json={'plan_id': W.quick, 'targets': ['http://localhost/'], 'persona_ids': []})
                assert r.status_code == 202, r.text
                jid = r.json()['id']
            with W.db() as c:  # started now on the test's clock
                c.execute("UPDATE job_environments SET created=? WHERE job_id=?", (clock[0], jid))
            clock[0] += 120
            W.jobs[jid] |= {'status': status, 'ended': clock[0], 'budget_usd': .5, 'usage': {'cost_usd': .1}} | job
            W.artifacts.append({'job_id': jid, 'created': clock[0], 'content': {'job': {'workspace_id': 'default', 'status': status,
                                'targets': ['http://localhost/'], 'ended': clock[0]}, 'findings': findings}})
            return jid

        async def tick():
            clock[0] += 60
            await notice(clock[0]); return await deliver(clock[0])

        def created():
            return [c for c in W.linear_calls if c[0] == 'issueCreate']

        # an old open high exists before anything is connected
        old = await run([F(0)])
        await one.get('/api/findings')
        clock[0] += 10
        assert (await one.put('/api/integrations/slack', json={'url': SLACK, 'channel_label': '#security'})).status_code == 200
        assert (await one.put('/api/integrations/linear', json={'api_key': 'lin_api_k', 'team_id': 'team-1', 'include_steps': True})).status_code == 200
        with W.db() as c:  # connected after the old run
            c.execute("UPDATE integrations SET connected_at=?", (clock[0],))
        await tick()
        assert not W.slack_posts and not created(), 'runs before connecting are never announced'

        # Focus 1: a later manual run that doesn't report the old finding: no issue for it, and a manual run with nothing new is silent
        await run([])
        await tick()
        assert not created() and not W.slack_posts, 'old findings never get an issue; manual nothing-new runs stay silent'

        # a schedule with a new high and a new medium
        r = await one.post(f'/api/environments/{W.env}/schedules', json=W.rule(name='Weekly buyer check', persona_ids=[]))
        S = r.json()['id']
        jid = await run([F(1), F(2, 'medium')], schedule=S)
        W.details[jid] = [F(1) | {'poc_description': 'Send the forged cookie'}]
        # Focus 2: two Console copies tick at once
        clock[0] += 60
        await asyncio.gather(notice(clock[0]), notice(clock[0]))
        await asyncio.gather(deliver(clock[0]), deliver(clock[0]))
        assert len(created()) == 1, created()
        issue = created()[0][1]['input']
        assert issue['priority'] == 2 and issue['title'] == '[Strix] Finding 1' and 'labelIds' not in issue
        assert 'Send the forged cookie' in issue['description'] and '/app/findings?open=' in issue['description']
        assert len(W.slack_posts) == 1, W.slack_posts
        msg = json.dumps(W.slack_posts[0])
        assert '🔴' in W.slack_posts[0]['text'] and '2 new' in W.slack_posts[0]['text'] and 'Weekly buyer check' in W.slack_posts[0]['text']
        assert 'ENG-401' in msg and 'SECRET-POC' not in msg and 'forged cookie' not in msg
        with W.db() as c:
            link = c.execute("SELECT l.* FROM finding_links l JOIN findings f ON f.id=l.finding_id WHERE f.title='Finding 1'").fetchone()
        assert link['issue_key'] == 'ENG-401' and link['created_by'] == 'auto' and link['last_state_type'] == 'unstarted'

        # a scheduled run with nothing new posts a short line, and the high seen again gets a comment
        await run([F(1), F(2, 'medium')], schedule=S)
        await tick()
        assert 'nothing new' in W.slack_posts[-1]['text'] and len(W.slack_posts) == 2
        comments = [c for c in W.linear_calls if c[0] == 'commentCreate']
        assert len(comments) == 1 and 'Seen again in the run of' in comments[0][1]['input']['body'] and comments[0][1]['input']['issueId'] == link['issue_id']

        # a person stopping their own run is silent; a timed-out run warns
        await run([], status='cancelled', stopped_by='one')
        await tick()
        assert len(W.slack_posts) == 2
        await run([], status='timed_out')
        await tick()
        assert '⚠️' in W.slack_posts[-1]['text'] and 'time limit' in W.slack_posts[-1]['text']
        # budget reached on a completed run with nothing new warns too
        await run([], usage={'cost_usd': .49})
        await tick()
        assert '⚠️' in W.slack_posts[-1]['text'] and 'budget' in W.slack_posts[-1]['text']
        posts = len(W.slack_posts)

        # Focus 4: Linear down → retried later, delivered once
        W.linear_fail = 503
        await run([F(3, 'critical')])
        await tick()
        assert created()[-1][1]['input']['title'] == '[Strix] Finding 3', 'tried once and failed'
        with W.db() as c:
            row = c.execute("SELECT * FROM integration_outbox WHERE kind='linear' AND done_at IS NULL").fetchone()
        assert row and row['attempts'] == 1 and row['next_try'] > clock[0] and 'unavailable' in row['error']
        W.linear_fail = None
        await deliver(clock[0] + 30)  # not due yet: the first retry waits 60 s
        with W.db() as c:
            assert c.execute("SELECT count(*) AS n FROM integration_outbox WHERE kind='linear' AND done_at IS NULL").fetchone()['n'] == 1
        clock[0] += 120
        await tick()
        assert [c[1]['input']['title'] for c in created()].count('[Strix] Finding 3') == 2, 'one failed try, one delivered'
        with W.db() as c:
            assert c.execute("SELECT count(*) AS n FROM finding_links l JOIN findings f ON f.id=l.finding_id WHERE f.title='Finding 3'").fetchone()['n'] == 1

        # Focus 5: 12 new critical/high → 5 issues + 1 overflow, and Slack says so
        before = len(created())
        await run([F(10 + i, 'critical' if i < 2 else 'high') for i in range(12)])
        await tick()
        new = created()[before:]
        assert len(new) == 6, len(new)
        over = new[-1][1]['input']
        assert '7 more critical/high findings' in over['description'] and over['priority'] == 2, 'the 2 criticals got their own issues; the rest are high'
        assert '5 issues opened in Linear, 7 more listed in ENG-' in json.dumps(W.slack_posts[-1])

        # a fixed linked finding found again: the issue moves to Todo with a comment
        with W.db() as c:
            fid = c.execute("SELECT id FROM findings WHERE title='Finding 1'").fetchone()['id']
            c.execute("UPDATE findings SET status='fixed' WHERE id=?", (fid,))
        await run([F(1)], schedule=S)
        await tick()
        upd = [c for c in W.linear_calls if c[0] == 'issueUpdate']
        assert upd[-1][1] == {'id': link['issue_id'], 'input': {'stateId': 'st-todo'}}
        assert 'Found again in the run of' in [c for c in W.linear_calls if c[0] == 'commentCreate'][-1][1]['input']['body']
        assert '1 new' in W.slack_posts[-1]['text'], 'a reopened finding counts as new'
        assert 'opened in Linear' not in json.dumps(W.slack_posts[-1]), 'no issue was opened for a finding that already had one'
        # fixed again; the next run of the environment doesn't find it: fix confirmed
        with W.db() as c:
            c.execute("UPDATE findings SET status='fixed' WHERE id=?", (fid,))
        jid = await run([F(2, 'medium')], schedule=S)
        await tick()
        assert 'fix confirmed' in [c for c in W.linear_calls if c[0] == 'commentCreate'][-1][1]['input']['body']
        with W.db() as c:
            assert c.execute("SELECT confirmed_job FROM findings WHERE id=?", (fid,)).fetchone()['confirmed_job'] == jid
        confirms = sum('fix confirmed' in c[1]['input']['body'] for c in W.linear_calls if c[0] == 'commentCreate')
        await run([F(2, 'medium')], schedule=S)
        await tick()
        assert sum('fix confirmed' in c[1]['input']['body'] for c in W.linear_calls if c[0] == 'commentCreate') == confirms, 'a fix is confirmed once'
        with W.db() as c:
            assert c.execute("SELECT confirmed_job FROM findings WHERE id=?", (fid,)).fetchone()['confirmed_job'] == jid, 'the first confirming run stays'

        # after an outage, queued work goes out in the order it was queued
        W.linear_fail = 503
        await run([F(30, 'critical')])
        await tick()  # first try fails
        with W.db() as c:  # the older row is in a long backoff
            c.execute("UPDATE integration_outbox SET next_try=? WHERE kind='linear' AND done_at IS NULL", (clock[0] + 3600,))
        await run([F(31, 'critical')])
        W.linear_fail = None
        mark = len(W.linear_calls)
        await tick()
        assert not any(c[0] == 'issueCreate' for c in W.linear_calls[mark:]), 'the younger row waits behind the older one'
        clock[0] += 3600
        await tick()
        order = [c[1]['input']['title'] for c in W.linear_calls[mark:] if c[0] == 'issueCreate']
        assert order == ['[Strix] Finding 30', '[Strix] Finding 31'], order

        # a lasting Linear failure: rows closed, the card says so, no more calls
        W.linear_fail = 401
        await run([F(40)])
        await tick()
        calls = len(W.linear_calls)
        g = (await one.get('/api/integrations')).json()['linear']
        assert 'rejected' in g['last_error']
        clock[0] += 7200
        await tick()
        assert len(W.linear_calls) == calls
        with W.db() as c:
            assert c.execute("SELECT count(*) AS n FROM integration_outbox WHERE kind='linear' AND done_at IS NULL").fetchone()['n'] == 0
        W.linear_fail = None

        # a schedule pausing itself posts ⏸
        with W.db() as c:
            c.execute("DELETE FROM assessment_plans WHERE id=?", (W.quick,))
            c.execute("UPDATE schedules SET next_run=? WHERE id=?", (clock[0] - 1, S))
        await W.app.state.run_due_schedules(clock[0])
        await tick()
        assert '⏸' in W.slack_posts[-1]['text'] and 'Plan deleted' in W.slack_posts[-1]['text']

        # a run the Worker no longer knows, 8 days old, is marked noticed without sending
        with W.db() as c:
            c.execute("INSERT INTO job_environments (job_id, environment_id, started_by, created) VALUES (?,?,?,?)", ('f' * 32, W.env, 'one', clock[0] - 1))
        clock[0] += 8 * 86400
        posts = len(W.slack_posts)
        await tick()
        with W.db() as c:
            assert c.execute("SELECT count(*) AS n FROM run_notices WHERE job_id=?", ('f' * 32,)).fetchone()['n'] == 2
        assert len(W.slack_posts) == posts
        # delivered rows older than 30 days are cleaned up
        clock[0] += 31 * 86400
        await tick()
        with W.db() as c:
            assert c.execute("SELECT count(*) AS n FROM integration_outbox").fetchone()['n'] == 0
    print('Passed: finished runs announced once; Slack without exploit details; Linear issues capped at 5 + overflow; retries, lasting stop, reopen and confirm.')

asyncio.run(main())
