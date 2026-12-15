"""0.19.1: an assessment's findings carry the IDs its reports use (F-1, F-2 ...), so a note from a coding agent that
says "F-3 fixed" can be put on the right finding. Numbered exactly like the report: most severe first, then CVSS, then title."""
import os, sys, pathlib, asyncio, json, base64, time, re
from unittest.mock import patch
from itsdangerous import TimestampSigner
import httpx
R = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(R))
from tests.pg import temporary_database
from app.agent_report import compose, report_refs
J = lambda i: f'{i:032x}'

# The helper numbers like the report it belongs to.
tracked = [{'id': 'm', 'title': 'Medium thing', 'severity': 'medium', 'details': {}},
           {'id': 'b', 'title': 'B high', 'severity': 'high', 'details': {'cvss': 7.1}},
           {'id': 'a', 'title': 'A high', 'severity': 'high', 'details': {'cvss': 9.0}},
           {'id': 'z', 'title': 'Zed critical', 'severity': 'critical', 'details': {}}]
refs = report_refs(tracked)
assert refs == {'z': 'F-1', 'a': 'F-2', 'b': 'F-3', 'm': 'F-4'}, refs
text = compose({'id': 'j'}, tracked, None, '')
in_report = {t: f'F-{n}' for n, t in re.findall(r'^### F-(\d+) · \w+ · (.+)$', text, re.M)}
assert {f['id']: in_report[f['title']] for f in tracked} == refs, (in_report, refs)


async def console():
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
                # last_seen puts them in a different order than the report, so the test sees the sort.
                for i, (fid, title, sev, cvss) in enumerate([('m', 'Medium thing', 'medium', None), ('b', 'B high', 'high', 7.1),
                                                             ('a', 'A high', 'high', 9.0), ('z', 'Zed critical', 'critical', None)]):
                    c.execute("INSERT INTO findings (id,workspace_id,scope_key,match_key,title,severity,status,first_seen,last_seen,first_job,last_job) "
                              "VALUES (?,'default','env:e1',?,?,?,'open',0,?,?,?)", (fid, 'k' + fid, title, sev, 100 - i if fid != 'b' else 500, J(1), J(1)))
                    c.execute("INSERT INTO finding_occurrences (finding_id,job_id,severity,seen,details) VALUES (?,?,?,1,?::jsonb)",
                              (fid, J(1), sev, json.dumps({'title': title, 'cvss': cvss} if cvss else {'title': title})))
                c.execute("INSERT INTO findings (id,workspace_id,scope_key,match_key,title,severity,status,first_seen,last_seen,first_job,last_job) "
                          "VALUES ('o','default','env:e1','ko','Other run','critical','open',0,999,?,?)", (J(2), J(2)))
                c.execute("INSERT INTO finding_occurrences (finding_id,job_id,severity,seen) VALUES ('o',?,'critical',1)", (J(2),))
                # Findings of one run share last_seen: saving a status must not move them (Postgres returns ties in any order).
                for fid in ('t1', 't2', 't3', 't4', 't5'):
                    c.execute("INSERT INTO findings (id,workspace_id,scope_key,match_key,title,severity,status,first_seen,last_seen,first_job,last_job) "
                              "VALUES (?,'default','env:e1',?,'Same','low','open',0,50,?,?)", (fid, 'k' + fid, J(3), J(3)))
            real = httpx.AsyncClient
            def mock(*a, **kw):
                kw['transport'] = httpx.MockTransport(lambda req: httpx.Response(200, json=[]))
                return real(*a, **kw)
            import app.web as web
            with patch.object(web.httpx, 'AsyncClient', mock):
                async with real(transport=httpx.ASGITransport(app=app), base_url='http://localhost:8787') as c:
                    c.cookies.set('strix_session', TimestampSigner(env['SESSION_SECRET']).sign(base64.b64encode(json.dumps({'sid': 'one'}).encode())).decode())
                    r = (await c.get('/api/findings', params={'job': J(1)})).json()
                    assert [(x['id'], x['ref']) for x in r] == [('z', 'F-1'), ('a', 'F-2'), ('b', 'F-3'), ('m', 'F-4')], r
                    r = (await c.get('/api/findings', params={'job': J(2)})).json()
                    assert [(x['id'], x['ref']) for x in r] == [('o', 'F-1')], 'numbered per assessment, like its report'
                    r = (await c.get('/api/findings')).json()
                    assert all('ref' not in x for x in r), 'across assessments there is no report number to show'
                    before = [x['id'] for x in r]
                    h = {'Origin': 'http://localhost:8787', 'X-CSRF-Token': 'csrf-one'}
                    for fid in ('t1', 't2', 'a', 't1'):
                        assert (await c.put(f'/api/findings/{fid}/status', json={'status': 'fixed', 'note': 'done by the agent'}, headers=h)).status_code == 200
                        assert [x['id'] for x in (await c.get('/api/findings')).json()] == before, 'saving a status keeps every row where it was'
                    assert [x['id'] for x in (await c.get('/api/findings', params={'job': J(1)})).json()] == ['z', 'a', 'b', 'm'], 'and in the assessment'

asyncio.run(console())

# The UI shows it on each row and in the dialog title, and Copilot knows it.
main = (R / 'frontend/src/main.jsx').read_text()
jf = main[main.index('function JobFindings('):main.index('\nfunction ', main.index('function JobFindings(') + 10)]
assert '{x.ref&&<span className="finding-ref">{x.ref}</span>}' in jf, 'each row starts with its report ID'
assert 'refs={Object.fromEntries((items||[]).map(x=>[x.id,x.ref]))}' in jf
fd = main[main.index('function FindingDetail('):main.index('\nfunction', main.index('function FindingDetail(') + 10)]
assert 'function FindingDetail({id,ids,refs,' in fd
assert '{refs?.[id]&&<span className="finding-ref" title="This finding’s ID in this assessment’s reports">{refs[id]}</span>}' in fd
assert 'report_id:refs?.[id]' in fd, 'Copilot can match "F-3" from an agent’s reply'
css = (R / 'frontend/src/style.css').read_text()
assert re.search(r'\.finding-ref\{[^}]*font-variant-numeric:tabular-nums[^}]*white-space:nowrap', css)
# The row grid gets a column for the ID, so severity, title and status stay lined up, on narrow screens too.
assert "className={'finding-row'+(x.ref?' has-ref':'')}" in jf
assert '.finding-row.has-ref{grid-template-columns:44px 72px minmax(0,1fr) auto}' in css
assert '.finding-row.has-ref{grid-template-columns:40px 62px minmax(0,1fr)}.finding-row.has-ref .finding-flags{grid-column:3}' in css
print('Passed: findings of an assessment carry their report IDs (F-1 ...), in report order, on each row and in the dialog.')
