"""0.17.0: the Activity panel (Graph, Timeline, Coverage) on a finished assessment."""
import pathlib, re
R = pathlib.Path(__file__).resolve().parents[1]
main = (R / 'frontend/src/main.jsx').read_text()
act = (R / 'frontend/src/activity.jsx').read_text()
css = (R / 'frontend/src/style.css').read_text()
assert "ActivityView=lazy(()=>import('./activity.jsx'))" in main and '<ActivityPanel' in main and "'/api/jobs/'+id+'/events'" in main
assert '<AgentMap map={map}/>' not in main, 'the Activity panel replaces the Step map'
for s in ('role="tablist"', "'graph'", "'timeline'", "'coverage'", 'Show all steps', 'All agents', 'Seen, not tested', 'Out of scope',
          'Not a full inventory', 'Recorded before 0.17.0', 'onOpenFinding'):
    assert s in act, s
assert "function ActivityPanel({job,data}){const [params,setParams]=useSearchParams()" in main and "params.get('view')" in main, 'the open tab is kept in the URL'
assert 'dangerouslySetInnerHTML' not in act, 'run text is shown as text'
# Copilot gets counts only, never summaries or tasks
view = re.search(r"useCopilotView\('assessment'.*?\);", main, re.S).group(0)
assert 'activity:' in view and 'summary' not in view.split('activity:')[1][:300] and 'task' not in view.split('activity:')[1][:300]
for c in ('.activity-tabs', '.graph-canvas', '.timeline-list', '.coverage-host', '@media (max-width:768px)'):
    assert c in css, c
# 0.25.0: the Graph is a React Flow canvas (pan, zoom, minimap, controls), like ARTEX's exploration graph.
assert "from '@xyflow/react'" in act and "import '@xyflow/react/dist/style.css'" in act
assert "from './graph-model.js'" in act and 'buildGraph(data,{goal,open:opened})' in act and 'chainOf(' in act
for s in ('<ReactFlow', '<MiniMap', '<Controls', '<Background', 'nodeTypes', 'fitViewOptions', 'defaultViewport', 'nodesConnectable={false}',
          'zoomOnScroll={false}', 'panOnScroll={false}', 'preventScrolling={false}', 'onlyRenderVisibleElements'):
    assert s in act, s
assert 'className="graph-legend"' in act and all(w in act for w in ("'spawns'", "'learned'", "'proves'")), 'a legend names the kinds and lines'
assert "kind==='finding'" in act and 'onOpenFinding(n.data.findingId)' in act, 'a finding opens the finding dialog'
assert "<button type=\"button\" className={'graph-card-btn " in act and 'onNodeClick' not in act, 'cards are buttons: keyboard users open them too'
assert 'panOnDrag={!touch}' in act and "matchMedia('(pointer: coarse)')" in act, 'on touch one finger scrolls the page, two move the graph'
assert 'animated:' not in act, 'no animated lines (motion only on transform and opacity)'
assert "kind==='moreagents'" in act and 'setOpen(' in act, 'a folded fan-out opens in place'
assert re.search(r'@media \(pointer:coarse\)\{[^}]*react-flow__controls-button\{[^}]*40px', css), '40 px touch targets'
assert "kind==='agent'" in act and 'setAgent(' in act, 'an agent highlights its chain and opens its sheet'
assert "matchMedia('(prefers-reduced-motion: reduce)')" in act, 'no animated lines or fit with reduced motion'
assert re.search(r'\.graph-canvas\{[^}]*height:640px', css) and re.search(r'\.graph-canvas\{[^}]*height:460px', css), 'fixed height: the page never moves'
assert 'graph-grid' not in act and 'ResizeObserver' not in act, 'the 0.17.0 grid is gone'
assert 'seen_elsewhere' in act and 'Linked from pages' in act
assert 'useEffect(()=>{let live=true;setData(undefined)' in main, 'switching assessments never shows the previous run'

assert "data.partial?[['timeline','Timeline'],['coverage','Coverage']]" in act, 'older runs have no Graph: without tasks, notes or finding owners it is empty columns'
assert "const first=data&&data.partial?'timeline':'graph'" in main, 'older runs open on Timeline'
assert "visibility:view==='coverage'?'hidden':'visible'" in act, 'the agent filter keeps its space on Coverage, so the bar does not change height'
assert 'window.scrollBy(0,moved)' in act and 'overflow-anchor:none' in css, 'switching tabs keeps the tab bar where it was on screen'
print('Passed: Activity panel with a React Flow Graph, Timeline and Coverage tabs, kept in the URL, counts only for Copilot.')
