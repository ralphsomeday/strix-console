"""0.14.0: the Overview leads the workspace and the Findings page tracks findings across assessments."""
import pathlib,re
R=pathlib.Path(__file__).resolve().parents[1]
src=(R/'frontend'/'src'/'main.jsx').read_text();css=(R/'frontend'/'src'/'style.css').read_text()
assert '<Route index element={<Overview/>}' in src and '<Route path="assessments" element={<AssessmentList/>}' in src and '<Route path="findings" element={<Findings/>}' in src
nav=src[src.index('<nav onClick'):src.index('</nav>',src.index('<nav onClick'))]
order=[re.search(r'nav-text">([^<]+)<',x).group(1) for x in re.findall(r'<(?:NavLink|a)[^>]*>.*?</(?:NavLink|a)>',nav)]
assert order==['Overview','Applications','Personas','Assessments','Findings','Queue','Settings','Documentation'],order
ov=src[src.index('function Overview('):src.index('\nfunction ',src.index('function Overview('))]
for s in ["request('/api/overview')",'New this week','Fixed this week','Accepted risk','not found in last run','Running now','Plan with Copilot','/app/findings?','Start assessment']:assert s in ov,s
fi=src[src.index('function Findings('):src.index('\nfunction ',src.index('function Findings('))]
for s in ["'/api/findings?'",'Reopened','Not found in last run','useSearchParams','FindingDetail']:assert s in fi,s
fd=src[src.index('function FindingDetail('):src.index('\nfunction ',src.index('function FindingDetail('))]
for s in ["/status'",'FINDING_STATUS','X-CSRF-Token','/app/assessments/','note']:assert s in fd,s
assert "const FINDING_STATUS=[['open','Open'],['fixed','Fixed'],['accepted','Accepted risk'],['false_positive','False positive']];" in src
assert 'to="/app/assessments"' in src and '← All assessments' in src
assert '.overview-tiles{' in css and '.finding-row{' in css
assert "const SEV=[['critical','C','Critical'],['high','H','High'],['medium','M','Medium'],['low','L','Low'],['info','I','Info']];" in src,'Info is a level of its own'
for s in ['False positive',"'status=false_positive'",'Highest open findings','/app/findings?open=']:assert s in ov,s
assert '<option value="info">Info</option>' not in src,'Info comes from SEV once, not twice in the severity filter'
print('Passed: Overview and Findings pages, routes and sidebar order.')
