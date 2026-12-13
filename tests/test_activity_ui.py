"""0.17.0: the Activity panel (Graph, Timeline, Coverage) on a finished assessment."""
import pathlib, re
R = pathlib.Path(__file__).resolve().parents[1]
main = (R / 'frontend/src/main.jsx').read_text()
act = (R / 'frontend/src/activity.jsx').read_text()
css = (R / 'frontend/src/style.css').read_text()
assert "ActivityView=lazy(()=>import('./activity.jsx'))" in main and '<ActivityPanel' in main and "'/api/jobs/'+id+'/events'" in main
assert '<AgentMap map={map}/>' not in main, 'the Activity panel replaces the Step map'
for s in ('role="tablist"', "'graph'", "'timeline'", "'coverage'", 'Show all steps', 'All agents', 'Seen, not tested', 'Out of scope',
          'Not a full inventory', 'Recorded before 0.17.0', 'What they learned', 'onOpenFinding', 'ResizeObserver', '+N'.replace('N', '')):
    assert s in act, s
assert "function ActivityPanel({job,data}){const [params,setParams]=useSearchParams()" in main and "params.get('view')" in main, 'the open tab is kept in the URL'
assert 'dangerouslySetInnerHTML' not in act, 'run text is shown as text'
# Copilot gets counts only, never summaries or tasks
view = re.search(r"useCopilotView\('assessment'.*?\);", main, re.S).group(0)
assert 'activity:' in view and 'summary' not in view.split('activity:')[1][:300] and 'task' not in view.split('activity:')[1][:300]
for c in ('.activity-tabs', '.graph-grid', '.graph-lines', '.timeline-list', '.coverage-host', '@media (max-width:768px)'):
    assert c in css, c
assert re.search(r'\.graph-lines[^{]*\{[^}]*pointer-events:none', css)
assert 'span 999' not in css and "gridRow:'2 / span '+" in act, 'the goal spans exactly the agent rows (no thousand empty grid rows)'
assert 'FANOUT' in act and "plural(r.agents,'more agent')" in act and 'hiddenFindings' in act, 'a wide fan-out folds, and says how many findings are folded'
assert 'seen_elsewhere' in act and 'Linked from pages' in act
assert 'useEffect(()=>{let live=true;setData(undefined)' in main, 'switching assessments never shows the previous run'

assert "data.partial?[['timeline','Timeline'],['coverage','Coverage']]" in act, 'older runs have no Graph: without tasks, notes or finding owners it is empty columns'
assert "const first=data&&data.partial?'timeline':'graph'" in main, 'older runs open on Timeline'
assert "visibility:view==='coverage'?'hidden':'visible'" in act, 'the agent filter keeps its space on Coverage, so the bar does not change height'
assert 'window.scrollBy(0,moved)' in act and 'overflow-anchor:none' in css, 'switching tabs keeps the tab bar where it was on screen'
print('Passed: Activity panel with Graph, Timeline and Coverage tabs, kept in the URL, counts only for Copilot.')
