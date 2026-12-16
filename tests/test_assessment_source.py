"""0.21.0: the Assessments list shows each run's source (Manual, Schedule, CI), filters by it and groups by it.
The source is already stored (job_environments.trigger) and returned by GET /api/jobs as trigger.kind; runs from before
0.15.0 have no trigger and count as manual. Filter and grouping live in the address."""
import json, pathlib, subprocess
R = pathlib.Path(__file__).resolve().parents[1]

def run(js):
    src = "import * as S from './frontend/src/assessment-source.js';" + js
    return json.loads(subprocess.run(['node', '--input-type=module', '-e', src], cwd=R, capture_output=True, text=True, check=True).stdout)

jobs = [{'id': 'a', 'trigger': {'kind': 'manual'}}, {'id': 'b', 'trigger': {'kind': 'schedule', 'schedule_name': 'Wed and Sun'}},
        {'id': 'c', 'trigger': {'kind': 'ci', 'schedule_name': 'On deploy'}}, {'id': 'd'}, {'id': 'e', 'trigger': {'kind': 'schedule'}},
        {'id': 'f', 'trigger': {'kind': 'something-new'}}, {'id': 'g', 'trigger': {'kind': 'claude'}}]
J = json.dumps(jobs)

# Source of a run: no trigger (before 0.15.0) or an unknown kind is manual.
assert run(f"console.log(JSON.stringify({J}.map(S.sourceOf)))") == ['manual', 'schedule', 'ci', 'manual', 'schedule', 'manual', 'claude']
# Counts per source, for the filter chips.
assert run(f"console.log(JSON.stringify(S.sourceCounts({J})))") == {'all': 7, 'manual': 3, 'schedule': 2, 'ci': 1, 'claude': 1}
# Filter keeps the list order; an unknown filter shows everything.
assert run(f"console.log(JSON.stringify(S.bySource({J},'schedule').map(j=>j.id)))") == ['b', 'e']
assert run(f"console.log(JSON.stringify(S.bySource({J},'nonsense').map(j=>j.id)))") == ['a', 'b', 'c', 'd', 'e', 'f', 'g']
# Groups: Manual, Scheduled, CI in that order, list order inside, empty groups left out.
groups = run(f"console.log(JSON.stringify(S.groupBySource({J}).map(g=>[g.id,g.label,g.jobs.map(j=>j.id)])))")
assert groups == [['manual', 'Manual', ['a', 'd', 'f']], ['schedule', 'Scheduled', ['b', 'e']], ['ci', 'CI', ['c']], ['claude', 'Claude', ['g']]], groups
assert run("console.log(JSON.stringify(S.groupBySource([{id:'x',trigger:{kind:'ci'}}]).map(g=>g.id)))") == ['ci']
# The address holds the view: ?source=ci&group=source, keeping ?view=archived; defaults are left out of the address.
assert run("console.log(JSON.stringify(S.readView('?view=archived&source=ci&group=source')))") == {'source': 'ci', 'grouped': True}
assert run("console.log(JSON.stringify(S.readView('?source=bogus')))") == {'source': 'all', 'grouped': False}
assert run("console.log(JSON.stringify(S.viewSearch('?view=archived',{source:'schedule'})))") == '?view=archived&source=schedule'
assert run("console.log(JSON.stringify(S.viewSearch('?view=archived&source=ci&group=source',{source:'all',grouped:false})))") == '?view=archived'
assert run("console.log(JSON.stringify(S.viewSearch('',{grouped:true})))") == '?group=source'

main = (R / 'frontend/src/main.jsx').read_text()
i = main.index('function AssessmentList('); al = main[i:main.index('\nfunction ', i + 10)]
assert "from './assessment-source.js'" in main
assert 'viewSearch(window.location.search,change)' in al, 'a click reads the address as it is now (two quick clicks once lost the grouping)'
assert 'readView(loc.search)' in al and 'bySource(jobs,view.source)' in al, 'the list reads filter and grouping from the address'
assert 'className="filter-bar source-filter" role="radiogroup" aria-label="Filter by source"' in al
assert 'role="switch" aria-checked={view.grouped}' in al and 'Group by source' in al
assert 'groupBySource(shown)' in al and 'className="source-group"' in al, 'grouped view has one section per source'
assert 'No ${SOURCE_LABEL[view.source].toLowerCase()} assessments' in al or "SOURCE_EMPTY[view.source]" in al, 'an empty filter says so'
assert 'const selectable=shown.filter(' in al, 'select all picks the visible rows only'
assert '<SourceTag job={j}/>' in al and 'source:sourceOf(j)' in al, 'each row shows its source; Copilot sees it'
assert 'function SourceTag(' in main and '<TriggerLine job={j} tagged/>' in al
css = (R / 'frontend/src/style.css').read_text()
assert '.source-tag' in css and '.source-group' in css and '.list-tools' in css
print('Passed: assessments show their source, and the list filters and groups by it from the address.')
