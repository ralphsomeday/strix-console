"""0.18.4: a Console sign-in lasts 1 hour without activity by default (it was 15 minutes), adjustable with
SESSION_IDLE_MINUTES from 15 to 120. The eight-hour maximum stays. Keycloak's own idle timeout follows the same value.

Regression: the session cookie was signed with a 15-minute max age and Starlette re-sends it only when the session
changes, so every sign-in ended 15 minutes after signing in, however active the operator was. The cookie now lives
for the eight-hour maximum; the server alone decides idle expiry."""
import asyncio, base64, json, os, pathlib, sys, time
R = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(R))
from unittest.mock import patch
import httpx
from itsdangerous import TimestampSigner
from app.common import session_idle_seconds

# The setting: 1 hour by default, kept between 15 minutes and 2 hours, a bad value falls back to the default.
for value, expected in ((None, 3600), ('', 3600), ('30', 1800), ('120', 7200), ('5', 900), ('600', 7200), ('soon', 3600), ('45.5', 3600)):
    with patch.dict(os.environ, {} if value is None else {'SESSION_IDLE_MINUTES': value}, clear=True):
        assert session_idle_seconds() == expected, (value, session_idle_seconds())


async def main():
    from tests.pg import temporary_database
    with temporary_database() as dsn:
        env = {'APP_ENV': 'local', 'PUBLIC_BASE_URL': 'http://localhost:8787', 'OIDC_ISSUER': 'http://localhost:8789/realms/strix', 'OIDC_CLIENT_ID': 'test-client',
               'OIDC_CLIENT_SECRET': 't' * 40, 'SESSION_SECRET': 's' * 40, 'SETTINGS_ENCRYPTION_KEY': 'e' * 40, 'PERSONA_SECRET': 'p' * 48, 'WORKER_TOKEN': 'w' * 40,
               'WORKER_URL': 'http://worker.internal', 'DATABASE_URL': dsn, 'SCAN_ALLOWED_HOSTS': 'localhost', 'MAX_SCAN_BUDGET_USD': '1',
               'UPDATE_CHECK_DISABLED': '1'}
        for minutes, idle in ((None, 3600), ('30', 1800)):
            with patch.dict(os.environ, env | ({'SESSION_IDLE_MINUTES': minutes} if minutes else {}), clear=True):
                from app.common import database
                from app.web import create_app
                app = create_app()
                with database() as c:
                    c.execute('DELETE FROM sessions'); c.execute('DELETE FROM session_deadlines')
                    c.execute('INSERT INTO sessions VALUES (?,?,?,?)', ('one', 'one', 'csrf-one', time.time() + 10))
                    c.execute('INSERT INTO session_deadlines VALUES (?,?)', ('one', time.time() + 8 * 3600))
                class SignedEarlier(TimestampSigner):
                    def get_timestamp(self):
                        return int(time.time()) - 3 * 3600  # signed in 3 hours ago, active since
                cookie = SignedEarlier(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid': 'one'}).encode())).decode()
                cookie_age = next(m.kwargs['max_age'] for m in app.user_middleware if m.cls.__name__ == 'SessionMiddleware')
                assert cookie_age == 8 * 3600, 'the cookie lasts the 8-hour maximum; the server enforces the idle timeout'

                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost:8787') as c:
                    c.cookies.set('strix_session', cookie)
                    r = await c.get('/api/updates')
                    assert r.status_code == 200, ('a sign-in 3 hours old that is still in use keeps working', r.text)
                with database() as c:
                    left = c.execute("SELECT expires FROM sessions WHERE sid='one'").fetchone()['expires'] - time.time()
                assert idle - 30 < left <= idle, (minutes, left)
                # Activity never pushes a session past its eight-hour maximum.
                with database() as c:
                    c.execute("UPDATE session_deadlines SET expires=? WHERE sid='one'", (time.time() + 600,))
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost:8787') as c:
                    c.cookies.set('strix_session', cookie)
                    assert (await c.get('/api/updates')).status_code == 200
                with database() as c:
                    assert c.execute("SELECT expires FROM sessions WHERE sid='one'").fetchone()['expires'] - time.time() <= 600

    web = (R / 'app/web.py').read_text()
    assert '+ 900' not in web and 'max_age=900' not in web and 'max_age=8 * 3600' in web, 'no 15-minute session left in the Console'
    realm = json.loads((R / 'deploy/railway/strix-realm.json').read_text())
    assert realm['ssoSessionIdleTimeout'] == 3600, 'a new Keycloak starts with the same 1-hour idle timeout'

asyncio.run(main())
print('Passed: sign-ins last 1 hour idle by default, SESSION_IDLE_MINUTES adjusts it (15-120), the 8-hour maximum holds.')
