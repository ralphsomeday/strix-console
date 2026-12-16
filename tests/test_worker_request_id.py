"""0.24.0: a start repeated with the same request id gets the assessment already queued, also while new ones are refused,
and two at once make one. The summary finds a job by its request id and says what its cost rests on."""
import asyncio, os, pathlib, sys, tempfile
from unittest.mock import patch
import httpx
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from tests.pg import temporary_database
H = {'X-Worker-Token': 'w' * 40, 'X-Operator': 'one', 'X-Approved-Target': 'localhost', 'X-LLM-API-Key': 'k' * 24, 'X-LLM-Model': 'openai/m', 'X-Workspace': 'default'}


async def main():
    with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ, {'APP_ENV': 'test', 'WORKER_TOKEN': 'w' * 40, 'WORKER_DATA_DIR': td, 'DATABASE_URL': dsn, 'MAX_SCAN_BUDGET_USD': '1', 'MAX_QUEUED_SCANS': '2', 'PATH': os.environ['PATH']}, clear=True):
        from app.worker import create_app
        from app.common import database
        app = create_app()
        from app.migrations import WORKER_MIGRATIONS, apply
        with database() as c: apply(c, 'worker', WORKER_MIGRATIONS)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://worker') as c:  # no lifespan: nothing claims the jobs
            scan = {'targets': ['http://localhost/'], 'authorized': True, 'budget_usd': .5}
            post = lambda rid: c.post('/jobs', headers=H, json={'scan': scan} | ({'request_id': rid} if rid else {}))
            got = await asyncio.gather(*(post('a' * 32) for _ in range(5)))
            assert {r.status_code for r in got} == {202} and len({r.json()['id'] for r in got}) == 1, [r.text for r in got]
            jid = got[0].json()['id']
            assert (await post(None)).json()['id'] != jid
            assert (await post('b' * 32)).status_code == 429, 'the queue is full'
            assert (await post('a' * 32)).json()['id'] == jid, 'but this one is already in it'
            assert (await post('not an id')).status_code == 422
            with database() as db: db.execute("UPDATE jobs SET input_tokens=7, output_tokens=2, cost_usd=0 WHERE id=?", (jid,))
            assert (await c.get('/status', headers=H)).json()['request_ids'] is True, 'the Console only counts runs on a Worker that says it can'
            s = (await c.get('/jobs/summary', params={'request_ids': 'a' * 32 + ',' + 'b' * 32}, headers=H)).json()
            assert len(s) == 1 and (s[0]['id'], s[0]['request_id'], s[0]['input_tokens'], s[0]['output_tokens'], s[0]['started']) == (jid, 'a' * 32, 7, 2, None), s


asyncio.run(main())
print('Passed: a repeated start returns the assessment it already queued.')
