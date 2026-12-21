"""0.14.0: the Overview leads the workspace and the Findings page tracks findings across assessments."""
import pathlib,re
R=pathlib.Path(__file__).resolve().parents[1]
src=(R/'frontend'/'src'/'main.jsx').read_text();css=(R/'frontend'/'src'/'style.css').read_text()
assert '<Route index element={<Overview/>}' in src and '<Route path="assessments" element={<AssessmentList/>}' in src and '<Route path="findings" element={<Findings/>}' in src
nav=src[src.index('<nav onClick'):src.index('</nav>',src.index('<nav onClick'))]
order=[re.search(r'nav-text">([^<]+)<',x).group(1) for x in re.findall(r'<(?:NavLink|a)[^>]*>.*?</(?:NavLink|a)>',nav)]
assert order==['Overview','Applications','Personas','Assessments','Findings','Queue','Settings','Documentation'],order
ov=src[src.index('function Overview('):src.index('\nfunction ',src.index('function Overview('))]
for s in ["request('/api/overview')",'New in 30 days','Fixed in 30 days','this week','Accepted risk','not found in last run','Running now','Plan with Copilot','/app/findings?','Start assessment']:assert s in ov,s
fi=src[src.index('function Findings('):src.index('\nfunction ',src.index('function Findings('))]
for s in ["'/api/findings?'",'Reopened','Not found in last run','useSearchParams','FindingDetail']:assert s in fi,s
fd=src[src.index('function FindingDetail('):src.index('\nfunction ',src.index('function FindingDetail('))]
for s in ["/status'",'FINDING_STATUS','X-CSRF-Token','/app/assessments/','note']:assert s in fd,s
assert "const FINDING_STATUS=[['open','Open'],['fixed','Fixed'],['accepted','Accepted risk'],['false_positive','False positive']];" in src
assert 'to="/app/assessments"' in src and '← All assessments' in src
assert '.overview-tiles{' in css and '.finding-row{' in css
assert "const SEV=[['critical','C','Critical'],['high','H','High'],['medium','M','Medium'],['low','L','Low'],['info','I','Info']];" in src,'Info is a level of its own'
for s in ['False positive','status=false_positive','Highest open findings','/app/findings?open=']:assert s in ov,s
assert '<option value="info">Info</option>' not in src,'Info comes from SEV once, not twice in the severity filter'
# 0.26.0: safety first (headline, trend, applications with per-test lines), then what is running, spend last
ch=(R/'frontend'/'src'/'overview-charts.jsx').read_text()
assert "from './overview-charts.jsx'" in src
order=[ov.index(x) for x in ('className="overview-headline"','<TrendChart','className="overview-main"','<RunningNow','<SpendPanel')]
assert order==sorted(order),'headline, trend, applications, running now, spend: in that order'
for x in ['vs 30 days ago','<TestLine','open_30d_ago','o.spend']:assert x in ov,x
assert ov.index('<RunningNow')>ov.index('overview-apps'),'running sits after the applications in reading order'
for x in ['Open findings over time','role="radiogroup"','role="img"','aria-label=','onPointerMove','onPointerLeave','Found by each finished test','Spend','/progress',"slice(0,3)",'live-meta']:assert x in ch,x
assert 'setInterval(load,10000)' in ch and 'setInterval(load,3000)' not in ch,'the Overview polls running jobs every 10 s, not every 3'
assert "RANGES.some(([d])=>d===v)?v:30" in ch,'a stored range that is not offered falls back to 30 days'
assert "new Intl.DateTimeFormat" in ch or 'toLocaleDateString' in ch,'dates in the reader\'s own time zone'
assert '.workspace-content .overview-col>section.panel,.workspace-content .overview-col .overview-apps>section.panel{margin:0}' in css,'cards in a column are spaced by its gap only, not gap plus the stacked-panel margin'
assert '.overview-headline .headline-change.down' in css,'the change colour beats the muted small text'
assert '{c.before!=null&&(c.now>0||c.before>0)&&<small' in ov,'no "same vs 30 days ago" when there was nothing then and nothing now'
assert 'onPointerDown={move}' in ch,'a tap shows the day too'
assert 'useEffect(()=>setHover(null),[trend])' in ch,'a refresh never leaves the tooltip on another day'
assert 'waiting.slice(0,5)' in ch,'the queue in the side column is capped'
assert '{ac.before!=null&&(ac.now>0||ac.before>0)&&<span' in ov,'no 0 -> 0 chip, and none without a 30-day baseline'
assert 'archived ones included' not in ch,'deleted runs drop out of spend, so the copy promises nothing about them'
for x in ['.overview-headline{','.trend-chart{','.overview-main{','.test-line{','.spend-bars{','.trend-tip{']:assert x in css,x
assert re.search(r'\.trend-chart svg\{[^}]*width:100%',css),'charts scale to their card'
print('Passed: Overview and Findings pages, routes and sidebar order, and the 0.26.0 safety-first Overview.')
