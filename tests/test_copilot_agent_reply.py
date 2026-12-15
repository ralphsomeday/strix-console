"""0.20.0: paste a coding agent's reply ("F-3 | fixed | what changed") into Copilot on an assessment: Copilot proposes
every finding's status and note in one card, the operator applies them with one click, and the list stays in place."""
import pathlib, re, subprocess, json, tempfile
R = pathlib.Path(__file__).resolve().parents[1]
main = (R / 'frontend/src/main.jsx').read_text()
bridge = (R / 'frontend/src/bridge.js').read_text()
copilot = (R / 'frontend/src/copilot.jsx').read_text()
css = (R / 'frontend/src/style.css').read_text()
report = (R / 'app/agent_report.py').read_text()

# Page-level action sets add up (the assessment's own actions and its findings list); an open dialog still takes over.
# CI runs without node_modules: load a copy of bridge.js without its React import (pageState does not use React).
tmp = pathlib.Path(tempfile.mkdtemp()) / 'bridge.mjs'
tmp.write_text(re.sub(r"^import .* from 'react';\n", '', bridge, flags=re.M))
assert "from 'react'" not in tmp.read_text()
script = ("import {bridge,pageState} from " + json.dumps(tmp.as_uri()) + ";"
          "bridge.actionSets.push(Object.assign([{name:'raise_budget',label:'a'}],{overlay:false}));"
          "bridge.actionSets.push(Object.assign([{name:'set_finding_statuses',label:'b'}],{overlay:false}));"
          "const page=pageState().actions.map(a=>a.name);"
          "bridge.actionSets.push(Object.assign([{name:'set_finding_status',label:'c'}],{overlay:true}));"
          "console.log(JSON.stringify({page,dialog:pageState().actions.map(a=>a.name)}))")
out = json.loads(subprocess.run(['node', '--input-type=module', '-e', script], cwd=tmp.parent, capture_output=True, text=True, check=True).stdout)
assert out == {'page': ['raise_budget', 'set_finding_statuses'], 'dialog': ['set_finding_status']}, out

# The assessment's findings list offers the bulk action, keyed by report ID, and tells Copilot the IDs it shows.
i = main.index('function JobFindings(')
jf = main[i:main.index('\n// Strix writes findings', i)]
assert "name:'set_finding_statuses'" in jf and "label:'Apply these statuses and notes'" in jf
assert "useCopilotDetail('findings_of_this_assessment'" in jf and 'report_id:x.ref' in jf
assert 'preview:a=><AgentUpdates' in jf, 'the card shows a readable table, not JSON'
run = jf[jf.index("name:'set_finding_statuses'"):]
assert "'/api/findings/'+encodeURIComponent(f.id)+'/status'" in run and "method:'PUT'" in run and "'X-CSRF-Token':user.csrf" in run
assert 'STATUSES.includes(' in run, 'only the four statuses the Console knows'
assert '.slice(0,1000)' in run, 'notes fit the server limit'
assert 'await load()' in run, 'the list refreshes once at the end, in place'
assert 'Unknown ID' in run and 'skipped' in run, 'an ID this assessment does not have is reported, not guessed'
# The card can draw its own preview.
assert '{action?.preview?action.preview(a):' in copilot

# A hint and the prompt to give the agent, next to the findings.
assert 'function AgentPrompt(' in main and '<AgentPrompt/>' in jf
ap = re.search(r'function AgentPrompt\(.*?\n', main).group(0)
assert 'navigator.clipboard.writeText(AGENT_REPLY_PROMPT)' in ap and 'Copy prompt for your coding agent' in ap
assert 'Paste its reply into Copilot' in ap
assert 'F-3 | fixed |' in main, 'the prompt shows the exact line format'
# The report's own guide asks for the same lines, so a report given to an agent comes back ready to paste.
assert 'F-3 | fixed |' in report and 'false_positive' in report
assert '.agent-updates' in css
print('Passed: an agent reply pasted into Copilot becomes one card of statuses and notes, applied in one click.')
