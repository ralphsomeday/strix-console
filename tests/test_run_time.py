"""0.22.0: an assessment shows when it started, when it ended and how long it ran, on its page and in both reports.
The start is when a Worker picked the run up (jobs.started), not when it was queued (jobs.created). Runs from before
0.22.0 have no recorded start: theirs counts from the queue time and is marked approximate."""
import os, sys, pathlib, tempfile, asyncio, json, re
from unittest.mock import patch
import httpx
R = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(R))
from tests.pg import temporary_database
from app.run_time import run_time, duration_text
from app.agent_report import compose
from app.report_pdf import _cover_html

T = 1797000000
done = {'status': 'completed', 'created': T, 'started': T + 600, 'ended': T + 600 + 8040, 'worker_id': 'w'}
assert run_time(done) == {'started': T + 600, 'ended': T + 8640, 'seconds': 8040, 'approximate': False}, 'queue time is not run time'
assert run_time({**done, 'started': None}) == {'started': T, 'ended': T + 8640, 'seconds': 8640, 'approximate': True}, 'an older run'
assert run_time({**done, 'status': 'running', 'ended': None})['seconds'] is None, 'still running: no duration yet'
for status in ('cancelled', 'interrupted'):
    never = run_time({'status': status, 'created': T, 'ended': T + 50, 'started': None, 'worker_id': None})
    assert never['started'] is None and never['seconds'] is None, 'stopped in the queue: it never ran'
assert run_time({'status': 'queued', 'created': T})['started'] is None
assert run_time({**done, 'ended': T})['seconds'] == 0, 'a clock that differs between services never gives a negative duration'
assert [duration_text(s) for s in (0, 45, 605, 3600, 8040, 93600)] == ['0s', '45s', '10m 05s', '1h 00m', '2h 14m', '26h 00m']

JOB = {'id': 'a' * 32, 'target': 'https://shop.test/', 'mode': 'deep', 'budget_usd': 5, **done}
md = compose(JOB, [], None, '', include_meta=True)
cover = re.sub(r'<[^>]+>', '|', _cover_html(JOB))
for text in (md, cover):
    for label, value in (('Started', '2026-12-11 14:50 UTC'), ('Ended', '2026-12-11 17:04 UTC'), ('Duration', '2h 14m')):
        assert re.search(re.escape(label) + r'[| ]+' + re.escape(value) + r'[ ]*\|', text), (label, value, text[:900])
old = {**JOB, 'started': None}
assert 'about 2h 24m (includes any time in the queue)' in compose(old, [], None, '') and 'about 2h 24m (includes any time in the queue)' in _cover_html(old)

H = {'X-Worker-Token': 'w' * 40, 'X-Operator': 'one'}
async def worker_records_the_start():
    with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ, {'APP_ENV': 'test', 'WORKER_TOKEN': 'w' * 40, 'WORKER_DATA_DIR': td, 'DATABASE_URL': dsn, 'MAX_SCAN_BUDGET_USD': '1', 'PATH': os.environ['PATH']}, clear=True):
        from app.common import database
        from app.jobqueue import claim
        from app.migrations import apply, WORKER_MIGRATIONS
        from app.worker import create_app
        with database() as c:
            apply(c, 'worker', WORKER_MIGRATIONS)
            c.execute("INSERT INTO jobs (id,owner,scan,status,created,scanner_uid,budget_usd) VALUES (?,'one','{}','queued',?,30000,1)", ('b' * 32, T))
            assert claim(c, 'w1', budget_cap=None, now=T + 600)['started'] == T + 600
            c.execute("UPDATE jobs SET status='completed', ended=? WHERE id=?", (T + 8640, 'b' * 32))
        app = create_app()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://worker') as client:
            one = (await client.get('/jobs/' + 'b' * 32, headers=H)).json()
            listed = (await client.get('/jobs', headers={**H, 'X-Workspace': 'default'})).json()[0]
        assert one['run_time'] == listed['run_time'] == {'started': T + 600, 'ended': T + 8640, 'seconds': 8040, 'approximate': False}, one
asyncio.run(worker_records_the_start())

ui = (R / 'frontend/src/main.jsx').read_text(); css = (R / 'frontend/src/style.css').read_text()
assert '<dt>Duration</dt>' in ui and '<RunTime job={job}/>' in ui, 'the page shows the duration beside cost and tokens'
assert 'duration_seconds:job.run_time?.seconds' in ui, 'Copilot can answer how long it took'
assert 'began=job.run_time?.started||job.created' in ui and 'duration(now-began)' in ui, 'the live clock also counts from the real start'
assert '.usage-strip .run-span' in css
assert '@media(max-width:1100px){.usage-strip{grid-template-columns:repeat(5,minmax(0,1fr))}' in css, 'five tiles fill the row'
assert '@media(max-width:760px){.usage-strip{grid-template-columns:1fr 1fr}.usage-strip .run-cell{grid-column:1/-1}}' in css, 'on a phone the start and end have a full row'
print('Passed: start, end and duration on the page, in both reports and for Copilot; queue time excluded; older runs marked approximate.')
