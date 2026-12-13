import hashlib, hmac, json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import integrations as I

assert I.state_group('started') == 'open' and I.state_group('backlog') == 'open' and I.state_group('triage') == 'open'
assert I.state_group('unstarted') == 'open' and I.state_group('completed') == 'done' and I.state_group('canceled') == 'canceled'
assert I.PRIORITY == {'critical': 1, 'high': 2, 'medium': 3, 'low': 4, 'info': 0} and I.CAP == 5

f = {'id': 'f1', 'title': 'Session forgery', 'severity': 'high', 'endpoint': '/api/login', 'method': 'POST',
     'application': 'Shop', 'environment': 'Production', 'first_seen': 1.0,
     'details': {'description': 'Forged cookies accepted', 'impact': 'Account takeover', 'remediation': 'Rotate the secret',
                 'poc_script_code': 'curl SECRET-POC'}}
assert I.issue_title(f) == '[Strix] Session forgery'
body = I.issue_body(f, '1. curl https://x/login', 'https://c/app/findings?open=f1')
assert '## Steps to reproduce' in body and '1. curl https://x/login' in body and 'https://c/app/findings?open=f1' in body
assert '/api/login' in body and 'Account takeover' in body and 'Rotate the secret' in body
assert 'Steps to reproduce' not in I.issue_body(f, None, 'L')
over = I.overflow_body([f, f | {'id': 'f2', 'title': 'Other'}], 'the run of 14 Dec · Shop · Production', 'https://c')
assert 'Other' in over and 'https://c/app/findings?open=f2' in over

ctx = {'application': 'Shop', 'environment': 'Production', 'source': 'Weekly buyer check'}
med = f | {'id': 'm', 'severity': 'medium', 'title': 'Missing rate limit'}
msg = I.slack_run_new(ctx, [f, med], None, 'https://c/app/assessments/j1')
text = json.dumps(msg)
assert '🔴' in msg['text'] and '2 new' in msg['text'] and '1 High' in msg['text'] and '1 Medium' in msg['text']
assert 'SECRET-POC' not in text and 'Forged cookies' not in text and 'https://c/app/assessments/j1' in text
many = [f | {'id': str(i), 'title': 'T%d' % i} for i in range(9)]
assert sum('T%d' % i in json.dumps(I.slack_run_new(ctx, many, None, 'L')['blocks']) for i in range(9)) == 5
assert '🔴' not in I.slack_run_new(ctx, [med], None, 'L')['text']
assert '5 issues opened in Linear' in json.dumps(I.slack_run_new(ctx, many, '5 issues opened in Linear, 4 more listed in ENG-9', 'L'))
assert 'nothing new' in I.slack_run_quiet(ctx, 3, 'L')['text'] and '✅' in I.slack_run_quiet(ctx, 3, 'L')['text']
assert '⚠️' in I.slack_run_failed(ctx, 'hit the time limit', 'L')['text']
assert '⏸' in I.slack_schedule_paused('Weekly', 'Plan deleted', 'L')['text']

secret = 'whsec'
now = int(time.time() * 1000)
raw = json.dumps({'type': 'Issue', 'action': 'update', 'webhookTimestamp': now}).encode()
sig = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
assert I.verify_linear(raw, sig, secret, now)['type'] == 'Issue'
assert I.verify_linear(raw, 'bad', secret, now) is None and I.verify_linear(raw, None, secret, now) is None
assert I.verify_linear(raw, sig, secret, now + 61_000) is None
assert I.verify_linear(b'not json', hmac.new(secret.encode(), b'not json', hashlib.sha256).hexdigest(), secret, now) is None

t0 = 1000.0
assert I.next_try(t0, 0, t0) == t0 + 60 and I.next_try(t0, 3, t0 + 2000) == t0 + 2000 + 3600
assert I.next_try(t0, 4, t0 + 3600) == t0 + 3600 + 21600 and I.next_try(t0, 9, t0 + 86401) is None

assert I.valid_slack_url('https://hooks.slack.com/services/T0/B0/xyz')
for bad in ['http://hooks.slack.com/services/T/B/x', 'https://evil.com/services/x', 'https://hooks.slack.com.evil.com/services/x',
            'https://hooks.slack.com/services/T/B/x?redirect=1', 'https://user@hooks.slack.com/services/x', '']:
    assert not I.valid_slack_url(bad), bad

crit = [f | {'id': 'c%d' % i, 'severity': 'critical', 'first_seen': 10 + i} for i in range(3)]
high = [f | {'id': 'h%d' % i, 'first_seen': i} for i in range(9)]
first, rest = I.pick_auto(high + crit + [med, f | {'id': 'acc', 'status': 'accepted'}])
assert len(first) == 5 and len(rest) == 7 and [x['id'] for x in first[:3]] == ['c0', 'c1', 'c2'] and first[3]['id'] == 'h0'
assert 'acc' not in [x['id'] for x in first + rest] and 'm' not in [x['id'] for x in first + rest]
print('Passed: integration helpers (state groups, issue and Slack text without exploit details, HMAC window, backoff, Slack URL, cap of 5).')
