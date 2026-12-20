"""0.25.0: findings show while the assessment runs. The live progress reads Strix's vulnerabilities.json every few
seconds already but kept only counts; it now also returns the findings themselves, trimmed to the fields the Console
tracks anyway (findings.KEEP): never the PoC, evidence or HTTP exchanges. Fixture data only."""
import os, sys, json, pathlib, tempfile
R = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(R))
from app.progress import scan_progress, empty

uid = os.getuid()
with tempfile.TemporaryDirectory() as td:
    run = pathlib.Path(td) / 'run'; (run / '.state').mkdir(parents=True)
    (run / '.state' / 'agents.json').write_text(json.dumps({'statuses': {'a1': 'running'}, 'names': {'a1': 'Supabase RLS agent'}}))
    vulns = [{'title': 'IDOR on profiles', 'severity': 'High', 'endpoint': '/rest/v1/profiles', 'method': 'GET', 'agent_id': 'a1',
              'description': 'A broker reads another firm\'s profiles. ' * 80, 'impact': 'Cross-tenant read', 'remediation_steps': 'Add an RLS policy',
              'cvss': 7.5, 'poc_script_code': 'curl SECRET', 'evidence': 'HTTP/1.1 200 BODY', 'request': 'GET /x', 'agent_name': 'ignored'},
             {'title': 'Team member disclosure', 'severity': 'weird', 'agent_id': 'gone'},
             'not a finding']
    vulns += [{'title': f'Extra {i}', 'severity': 'low'} for i in range(60)]
    (run / 'vulnerabilities.json').write_text(json.dumps(vulns))
    p = scan_progress(run, expected_uid=uid)
    found = p['found']
    assert len(found) == 50, len(found)
    assert found[-1]['title'] == 'Extra 59' and found[0]['title'] == 'Extra 10', 'the newest 50, in file order: new ones arrive at the end'
    first = next(f for f in found if f['title'] == 'IDOR on profiles') if any(f['title'] == 'IDOR on profiles' for f in found) else None
    assert first is None, 'past 50, the oldest are left out (the counts still include them)'
    assert sum(p['findings'].values()) == 63, 'counts are unchanged (they include every entry)'

    (run / 'vulnerabilities.json').write_text(json.dumps(vulns[:3]))
    found = scan_progress(run, expected_uid=uid)['found']
    assert [f['title'] for f in found] == ['IDOR on profiles', 'Team member disclosure']
    idor = found[0]
    assert idor['severity'] == 'high' and idor['endpoint'] == '/rest/v1/profiles' and idor['method'] == 'GET' and idor['cvss'] == 7.5
    assert idor['agent'] == 'Supabase RLS agent', 'the agent is named from agents.json'
    assert found[1]['agent'] is None and found[1]['severity'] == 'low'
    assert idor['n'] == 0 and found[1]['n'] == 1, 'each keeps its place in the file, a stable key'
    assert len(idor['description']) <= 4000 and idor['impact'] == 'Cross-tenant read' and idor['remediation_steps'] == 'Add an RLS policy'
    blob = json.dumps(found)
    for secret in ('SECRET', 'BODY', 'GET /x', 'poc', 'evidence', 'request'):
        assert secret not in blob, secret

    (run / 'vulnerabilities.json').write_text('{not json')
    assert scan_progress(run, expected_uid=uid)['found'] == []
assert empty()['found'] == []

from app.progress import clip_found
c = clip_found([{'title': 'T', 'description': 'x' * 5000, 'cvss': 7.5, 'n': 3}])
assert len(c[0]['description']) <= 600 and c[0]['cvss'] == 7.5 and c[0]['n'] == 3, 'long text is cut for the live view (~90 KB at most per poll)'
worker = (R / 'app/worker.py').read_text()
assert 'clip_found(' in worker and worker.index('redact_json(data, values)') < worker.index('clip_found('), 'cut after redaction: a secret crossing the cut never leaves a prefix'

main = (R / 'frontend/src/main.jsx').read_text()
i = main.index('const LIVE_SECTIONS='); lf = main[i:main.index('\nfunction ', main.index('function LiveFindings(') + 10)]
assert '<LiveFindings' in main and "['queued','running'].includes(job.status)" in main
for s in ('Findings so far', 'aria-expanded', 'Description', 'Impact', 'How to fix', 'when the assessment ends', 'sev-pill'):
    assert s in lf, s
assert 'dangerouslySetInnerHTML' not in lf, 'run text is shown as text'
assert 'if(!list.length)return null' in lf, 'no empty section: hidden until the first finding'
assert 'key={f.n}' in lf and 'total=' in main, 'stable keys; the heading counts every finding'
css = (R / 'frontend/src/style.css').read_text()
import re
assert re.search(r'\.live-findings-list\{[^}]*max-height:[^}]*overflow-y:auto[^}]*overscroll-behavior:contain', css), 'a fixed-height pane: the page never moves'
print('Passed: findings show while the assessment runs, in a fixed pane, without PoC or HTTP.')
