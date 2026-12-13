"""0.15.1: while data loads, pages keep their shape: the heading shows at once, placeholders stand where numbers and rows
will be (never a fake 0), and parts that load later don't push the page down when they arrive."""
import pathlib
R=pathlib.Path(__file__).resolve().parents[1]
src=(R/'frontend'/'src'/'main.jsx').read_text();css=(R/'frontend'/'src'/'style.css').read_text()
def fn(name):
    i=src.index('function '+name+'(');return src[i:src.index('\nfunction ',i+10)]
ov=fn('Overview');assert 'if(!o)return <><div className="page-heading">' in ov and 'overview-tile skeleton-tile' in ov,'Overview title at once, placeholder tiles'
asm=fn('Assessment');assert 'if(!job)return <><Link className="back-link"' in asm and 'sk-title' in asm,'an assessment shows its back link and a title placeholder at once'
lst=fn('AssessmentList');assert "loading&&!jobs.length&&label!=='LLM connection'?<span className=\"skeleton sk-num\"" in lst,'no fake 0 while the list loads'
app=fn('Applications');assert 'setScheds(s);setApps(a)' in app,'environment cards appear with their schedules, not before them'
for c in ('.skeleton.sk-num{','.skeleton.sk-line{','.skeleton-tile{'):assert c in css,c
print('Passed: pages keep their shape while loading: headings at once, placeholders, no fake zeros, no late push-down.')
