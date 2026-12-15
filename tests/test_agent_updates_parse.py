"""0.20.1: the agent-reply card applied "0 findings" because the model sent the list in a shape the action did not read
(next to the action name instead of inside args, as JSON text, or keyed by ID). Every reasonable shape is read now, and a
card with nothing readable says so instead of reporting 0 updates. The Copilot box takes a 12-finding reply (20,000 chars)."""
import json, pathlib, subprocess
R = pathlib.Path(__file__).resolve().parents[1]
want = [{'id': 'F-1', 'status': 'fixed', 'note': 'Locked the bucket'}, {'id': 'F-6', 'status': 'accepted', 'note': 'By design'}]

def run(js):
    src = "import {actionArgs,findingUpdates} from " + json.dumps((R / 'frontend/src/action-args.js').as_uri()) + ";" + js
    return json.loads(subprocess.run(['node', '--input-type=module', '-e', src], capture_output=True, text=True, check=True).stdout)

# The action's arguments: inside args, beside the name, or as JSON text.
calls = [{'name': 'x', 'args': {'updates': want}, 'why': 'w'},
         {'name': 'x', 'updates': want, 'why': 'w'},
         {'name': 'x', 'args': json.dumps({'updates': want})}]
for c in calls:
    got = run(f"console.log(JSON.stringify(findingUpdates(actionArgs({json.dumps(c)}))))")
    assert got == want, (c, got)

# The list itself: a list, JSON text, keyed by ID, other key names, loose IDs and status words.
shapes = [
    {'updates': json.dumps(want)},
    {'updates': {'F-1': {'status': 'fixed', 'note': 'Locked the bucket'}, 'F-6': {'status': 'Accepted risk', 'note': 'By design'}}},
    {'findings': [{'report_id': 'f1', 'status': 'Fixed', 'notes': 'Locked the bucket'}, {'id': 'F 6', 'status': 'accepted_risk', 'reason': 'By design'}]},
    {'updates': [{'id': 1, 'status': 'FIXED', 'note': 'Locked the bucket'}, {'id': 'F-6', 'status': 'risk accepted', 'note': 'By design'}]},
    {'updates': 'F-1 | fixed | Locked the bucket\nF-6 — Accepted risk — By design'},
]
for s in shapes:
    got = run(f"console.log(JSON.stringify(findingUpdates({json.dumps(s)})))")
    assert got == want, (s, got)
# 0.20.2: a real model used its own key names ("verdicts", finding_id, verdict), so the reader finds F-IDs and
# statuses by value, under any key, at any depth.
any_keys = [
    {'verdicts': [{'finding_id': 'F-1', 'verdict': 'Fixed', 'notes': 'Locked the bucket'}, {'finding_id': 'F-6', 'verdict': 'Accepted risk', 'explanation': 'By design'}]},
    [{'ref': 'F-1', 'new_status': 'fixed', 'summary': 'Locked the bucket'}, {'ref': 'F-6', 'decision': 'accepted', 'summary': 'By design'}],
    {'payload': {'changes': [{'finding': 'F-1', 'result': 'fixed', 'detail': 'Locked the bucket'}, {'finding': 'F-6', 'result': 'accepted', 'detail': 'By design'}]}},
    {'statuses': {'F-1': 'fixed — Locked the bucket', 'F-6': {'verdict': 'accepted', 'why': 'By design'}}},
    {'lines': ['F-1 | fixed | Locked the bucket', 'F-6 | accepted | By design']},
    {'reply': 'F-1 — Fixed\n\nLocked the bucket\n\nF-6 — Accepted risk\n\nBy design'},
]
for s_ in any_keys:
    got = run(f"console.log(JSON.stringify(findingUpdates({json.dumps(s_)})))")
    assert got == want, (s_, got)
# The action's own wrapper is not a finding: its name and why are never read as one.
assert run("console.log(JSON.stringify(findingUpdates(actionArgs({name:'set_finding_statuses',why:'Apply F-1 fixed',args:{}}))))") == []
statuses = run("console.log(JSON.stringify(['false positive','False_Positive','not fixed','Open','wontfix'].map(s=>findingUpdates({updates:[{id:'F-2',status:s}]})[0].status)))")
assert statuses == ['false_positive', 'false_positive', 'open', 'open', 'wontfix'], statuses
assert run("console.log(JSON.stringify(findingUpdates({})))") == []
assert run("console.log(JSON.stringify(findingUpdates({updates:'nothing useful'})))") == []

main = (R / 'frontend/src/main.jsx').read_text()
copilot = (R / 'frontend/src/copilot.jsx').read_text()
assert "import {findingUpdates} from './action-args.js'" in main and "import {actionArgs} from './action-args.js'" in copilot
assert 'a=actionArgs(args)' in copilot, 'the card reads arguments wherever the model put them'
i = main.index('function JobFindings('); jf = main[i:main.index('\nfunction ', i + 10)]
assert 'const list=findingUpdates(a)' in jf and 'if(!list.length)throw new Error(' in jf, 'nothing readable is an error, not "Updated 0"'
assert 'empty:a=>!findingUpdates(a).length' in jf and 'action?.empty?.(a)' in copilot, 'the button is off when there is nothing to apply'
assert 'findingUpdates(a)' in main[main.index('function AgentUpdates('):main.index('\n', main.index('function AgentUpdates('))]
assert 'What Copilot sent' in copilot and 'JSON.stringify(a,null,2).slice(0,4000)' in copilot, 'a card it cannot read shows what it got'
assert 'maxLength={20000}' in copilot and 'maxLength={4000}' not in copilot
print('Passed: agent replies are read in every shape Copilot sends; an empty card says so; the box takes 20,000 characters.')
