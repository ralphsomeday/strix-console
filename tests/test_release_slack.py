"""0.18.0: a new Strix Console release is posted once to each workspace's Slack channel, with the steps to update."""
import asyncio, json, sys, pathlib, time
from unittest.mock import patch
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from tests.schedule_fixture import world
SLACK = 'https://hooks.slack.com/services/T0/B0/x'
NOTES = 'https://github.com/ralphsomeday/strix-console/releases/tag/v0.18.1'
HOW = 'https://github.com/ralphsomeday/strix-console/blob/main/deploy/railway/README.md#updates'


def status(latest=None, disabled=False):
    async def fake():
        return {'current': '0.18.0', 'latest': latest, 'available': bool(latest) and not disabled, 'notes_url': NOTES if latest else None,
                'how_to_url': HOW, 'disabled': disabled}
    return fake


async def main():
    async with world() as W:
        import app.web as web
        notice, deliver = W.app.state.notice_release, W.app.state.deliver_outbox
        clock = [time.time()]

        async def tick(answer):
            clock[0] += 60
            with patch.object(web, 'update_status', answer):
                await notice(clock[0])
            await deliver(clock[0])

        assert (await W.one.put('/api/integrations/slack', json={'url': SLACK, 'channel_label': '#security'})).status_code == 200
        assert (await W.one.put('/api/integrations/slack', headers={'X-Workspace': W.B}, json={'url': SLACK, 'channel_label': '#b'})).status_code == 200

        # Nothing newer (or the check is off): nothing is posted.
        await tick(status())
        await tick(status('0.18.1', disabled=True))
        assert W.slack_posts == []

        # A newer release: one message per connected workspace.
        await tick(status('0.18.1'))
        assert len(W.slack_posts) == 2, W.slack_posts
        msg = W.slack_posts[0]
        text = json.dumps(msg)
        assert 'Strix Console 0.18.1 is available' in msg['text'] and '0.18.0' in msg['text'], msg['text']
        for must in ('Console, Worker, Keycloak and Bootstrap', 'no assessment is running', NOTES, HOW, "What's new", 'How to update'):
            assert must in text, must

        # The same release is never posted twice, also when a second Console copy looks at the same time.
        await tick(status('0.18.1'))
        await asyncio.gather(tick(status('0.18.1')), tick(status('0.18.1')))
        assert len(W.slack_posts) == 2

        # A workspace that connects Slack later still hears about it once.
        W.C = (await W.one.post('/api/workspaces', json={'name':'Project C'})).json()['id']
        assert (await W.one.put('/api/integrations/slack', headers={'X-Workspace': W.C}, json={'url': SLACK, 'channel_label': '#c'})).status_code == 200
        await tick(status('0.18.1'))
        assert len(W.slack_posts) == 3

        # A disconnected Slack hears nothing; the next release is posted once more to the others.
        assert (await W.one.delete('/api/integrations/slack', headers={'X-Workspace': W.B})).status_code == 200
        await tick(status('0.18.2'))
        posted = [p['text'] for p in W.slack_posts[3:]]
        assert len(posted) == 2 and all('0.18.2' in t for t in posted), posted
    print('Passed: each release posted once per connected Slack, with the four services and links to notes and update steps.')

asyncio.run(main())
