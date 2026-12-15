"""0.18.0: the Console says when a newer Strix Console release exists, from this repository's GitHub Releases.
0.19.0: it also lists every newer release with its notes, for the What's new dialog."""
import asyncio, os, sys
from pathlib import Path
from unittest.mock import patch
import httpx
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app.updates as u

real = httpx.AsyncClient


def serve(answer, seen):
    def remote(req):
        seen.append(req)
        assert req.url.host == 'api.github.com' and req.url.path == '/repos/ralphsomeday/strix-console/releases' and req.url.params.get('per_page') == '20', req.url
        assert 'authorization' not in req.headers and 'cookie' not in req.headers, 'the check sends nothing about the deployment'
        return answer() if callable(answer) else answer
    def mock(*a, **kw):
        kw['transport'] = httpx.MockTransport(remote)
        return real(*a, **kw)
    return patch('app.updates.httpx.AsyncClient', mock)


def fresh(version='0.18.0'):
    u._cache = None
    u._checked = 0
    u.CURRENT = version


async def main():
    os.environ.pop('UPDATE_CHECK_DISABLED', None)
    release = {'tag_name': 'v0.18.1', 'html_url': 'https://github.com/ralphsomeday/strix-console/releases/tag/v0.18.1', 'prerelease': False, 'draft': False}

    # A newer stable release is offered, with its notes and the update steps.
    fresh(); seen = []
    with serve(httpx.Response(200, json=[release]), seen):
        s = await u.update_status()
        assert s['available'] and s['current'] == '0.18.0' and s['latest'] == '0.18.1', s
        assert s['notes_url'] == release['html_url'] and s['how_to_url'].endswith('deploy/railway/README.md#updates'), s
        # Cached: a second look within 6 hours asks GitHub nothing.
        assert (await u.update_status()) == s and len(seen) == 1

    # 0.18.2: a release published after a check shows up within 6 hours, not a day: the answer is cached 6 hours.
    fresh(); seen = []
    with serve(httpx.Response(200, json=[{**release, 'tag_name': 'v0.18.0'}]), seen), patch('app.updates.time.time', return_value=1000.0):
        assert not (await u.update_status())['available'] and len(seen) == 1
    with serve(httpx.Response(200, json=[release]), seen):
        with patch('app.updates.time.time', return_value=1000.0 + 6 * 3600 - 60):
            assert not (await u.update_status())['available'] and len(seen) == 1, 'still cached just before 6 hours'
        with patch('app.updates.time.time', return_value=1000.0 + 6 * 3600 + 1):
            assert (await u.update_status())['latest'] == '0.18.1' and len(seen) == 2, 'asked again after 6 hours'

    # The same or an older version is not an update; numbers compare as numbers (0.9.0 < 0.18.0).
    for tag in ('v0.18.0', 'v0.17.9', 'v0.9.0'):
        fresh(); seen = []
        with serve(httpx.Response(200, json=[{**release, 'tag_name': tag}]), seen):
            assert not (await u.update_status())['available'], tag

    # Pre-releases, drafts and odd tags are never offered.
    for extra in ({'prerelease': True}, {'draft': True}, {'tag_name': 'v0.19.0-rc1'}, {'tag_name': 'nightly'}):
        fresh(); seen = []
        with serve(httpx.Response(200, json=[{**release, **extra}]), seen):
            assert not (await u.update_status())['available'], extra

    # A notes link that is not on github.com is not passed to the page.
    fresh(); seen = []
    with serve(httpx.Response(200, json=[{**release, 'html_url': 'https://evil.example/x'}]), seen):
        s = await u.update_status()
        assert s['available'] and s['notes_url'] == 'https://github.com/ralphsomeday/strix-console/releases', s

    # GitHub down or rate-limited: no notice, no error, and no retry for an hour.
    for answer in (httpx.Response(403, json={'message': 'rate limited'}), lambda: (_ for _ in ()).throw(httpx.ConnectError('down'))):
        fresh(); seen = []
        with serve(answer, seen):
            s = await u.update_status()
            assert not s['available'] and s['current'] == '0.18.0', s
            await u.update_status()
            assert len(seen) == 1, 'a failed check waits before trying again'

    # Turned off: GitHub is never contacted.
    fresh(); seen = []
    os.environ['UPDATE_CHECK_DISABLED'] = '1'
    with serve(httpx.Response(200, json=[release]), seen):
        s = await u.update_status()
        assert not s['available'] and s['disabled'] and s['releases'] == [] and seen == [], s
    os.environ.pop('UPDATE_CHECK_DISABLED')

    # 0.19.0: every stable release newer than the running one, newest first, with its date and cleaned notes.
    def rel(v, body='', **kw):
        return {'tag_name': 'v' + v, 'html_url': 'https://github.com/ralphsomeday/strix-console/releases/tag/v' + v, 'prerelease': False, 'draft': False,
                'published_at': '2026-12-15T10:00:00Z', 'body': body, **kw}
    listing = [rel('0.18.0'), rel('0.19.0', '- Dialog'), rel('0.17.0'), rel('0.19.2', 'rc', prerelease=True), rel('0.20.0', 'wip', draft=True),
               rel('0.19.1', '## Fixed\n- Thing', published_at='2026-12-20T08:00:00Z'), rel('0.18.5', None)]
    fresh('0.18.4'); seen = []
    with serve(httpx.Response(200, json=listing), seen):
        s = await u.update_status()
    assert s['available'] and s['latest'] == '0.19.1' and s['notes_url'].endswith('/tag/v0.19.1'), s
    assert [r['version'] for r in s['releases']] == ['0.19.1', '0.19.0', '0.18.5'], s['releases']
    first = s['releases'][0]
    assert first == {'version': '0.19.1', 'date': '2026-12-20', 'url': 'https://github.com/ralphsomeday/strix-console/releases/tag/v0.19.1', 'notes': '## Fixed\n- Thing'}, first
    assert s['releases'][2]['notes'] == '', 'a release without notes still shows'

    # Up to date: no list. Turned off: no list.
    fresh('0.19.1'); seen = []
    with serve(httpx.Response(200, json=listing), seen):
        s = await u.update_status()
    assert not s['available'] and s['releases'] == [], s

    # Notes are text: no HTML, no images, links only to github.com, at most 4,000 characters.
    evil = ('Intro <script>alert(1)</script> <img src=x onerror=alert(1)> ![pic](https://evil.example/p.png) '
            '[docs](https://evil.example/a) [PR](https://github.com/ralphsomeday/strix-console/pull/5) [x](javascript:alert(1)) '
            '[gh](https://github.com.evil.example/a) `<b>code</b>`')
    fresh('0.18.4'); seen = []
    with serve(httpx.Response(200, json=[rel('0.19.0', evil, html_url='https://evil.example/r')]), seen):
        r = (await u.update_status())['releases'][0]
    assert r['url'] == 'https://github.com/ralphsomeday/strix-console/releases', r
    n = r['notes']
    assert 'evil' not in n and 'javascript' not in n and '<script' not in n and '<img' not in n and 'pic' not in n, n
    assert 'docs' in n and 'Intro' in n and '[PR](https://github.com/ralphsomeday/strix-console/pull/5)' in n, n
    assert '[gh](' not in n and 'gh' in n, n
    fresh('0.18.4'); seen = []
    with serve(httpx.Response(200, json=[rel('0.19.0', 'word ' * 3000)]), seen):
        n = (await u.update_status())['releases'][0]['notes']
    assert len(n) <= 4001 and n.endswith('…'), len(n)

    # At most 10 versions, the newest ones.
    fresh('0.1.0'); seen = []
    with serve(httpx.Response(200, json=[rel(f'0.{i}.0') for i in range(2, 20)]), seen):
        s = await u.update_status()
    assert [r['version'] for r in s['releases']] == [f'0.{i}.0' for i in range(19, 9, -1)], s['releases']

    # A list that is not a list, or holds junk, is a failed check: quiet.
    for junk in ({'message': 'x'}, ['x', None, 3], []):
        fresh('0.18.4'); seen = []
        with serve(httpx.Response(200, json=junk), seen):
            s = await u.update_status()
        assert not s['available'] and s['releases'] == [], (junk, s)

    # The running version is read from VERSION, the file the image ships.
    assert u.read_version() == (Path(__file__).resolve().parents[1] / 'VERSION').read_text().strip()
    await endpoint(release)
    print('Passed: newer stable releases listed with cleaned notes, latest offered, cached 6 hours, failures quiet, check can be turned off, signed-in only.')


async def endpoint(release):
    import json, base64, time
    from itsdangerous import TimestampSigner
    from tests.pg import temporary_database
    with temporary_database() as dsn:
        env = {'APP_ENV': 'local', 'PUBLIC_BASE_URL': 'http://localhost:8787', 'OIDC_ISSUER': 'http://localhost:8789/realms/strix', 'OIDC_CLIENT_ID': 'test-client',
               'OIDC_CLIENT_SECRET': 't' * 40, 'SESSION_SECRET': 's' * 40, 'SETTINGS_ENCRYPTION_KEY': 'e' * 40, 'PERSONA_SECRET': 'p' * 48, 'WORKER_TOKEN': 'w' * 40,
               'WORKER_URL': 'http://worker.internal', 'DATABASE_URL': dsn, 'SCAN_ALLOWED_HOSTS': 'localhost', 'MAX_SCAN_BUDGET_USD': '1'}
        with patch.dict(os.environ, env, clear=True):
            from app.common import database
            from app.web import create_app
            app = create_app()
            with database() as c:
                c.execute('INSERT INTO sessions VALUES (?,?,?,?)', ('one', 'one', 'csrf-one', time.time() + 900))
            fresh(); seen = []
            with serve(httpx.Response(200, json=[release]), seen):
                async with real(transport=httpx.ASGITransport(app=app), base_url='http://localhost:8787') as c:
                    assert (await c.get('/api/updates')).status_code == 401, 'signed-in only'
                    c.cookies.set('strix_session', TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid': 'one'}).encode())).decode())
                    r = await c.get('/api/updates')
                    assert r.status_code == 200 and r.json()['available'] and r.json()['latest'] == '0.18.1' and r.json()['releases'][0]['version'] == '0.18.1', r.text

asyncio.run(main())
