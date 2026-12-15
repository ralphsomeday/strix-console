"""0.14.11: the finding dialog steps to the previous/next finding of the list it was opened from (Findings page and an
assessment's Findings), with arrow buttons and the Left/Right keys, without closing."""
import pathlib
R=pathlib.Path(__file__).resolve().parents[1]
src=(R/'frontend'/'src'/'main.jsx').read_text()
d=src[src.index('function FindingDetail('):src.index('\nfunction ',src.index('function FindingDetail(')+10)]
assert 'function FindingDetail({id,ids,refs,onNavigate,onClose,onChange})' in src
assert "aria-label=\"Previous finding\"" in d and "aria-label=\"Next finding\"" in d and ' of {ids.length}' in d
assert "e.key==='ArrowLeft'" in d and "e.key==='ArrowRight'" in d and "closest?.('input,textarea,select,[contenteditable],.copilot-drawer')" in d,'arrows never steal typing'
assert src.count('ids={(items||[]).map(x=>x.id)}')==2,'both lists pass their order'
assert "setD(null)" in d and 'got.current.get(id)' in d,'the old finding never shows (or saves) under the new id: cached or cleared'
# 0.15.1: stepping keeps the dialog's size; a finding-shaped placeholder shows while loading; neighbours are fetched ahead
assert 'setHold(panel.current?.offsetHeight||0)' in d and 'style={hold?{minHeight:hold}:undefined}' in d,'the panel keeps its height while the next finding loads'
assert '<FindingSkeleton/>' in d and 'function FindingSkeleton(' in src,'a placeholder shaped like a finding, not three bars'
assert '[prev,next].forEach' in d and 'got.current.set(' in d,'previous and next are loaded ahead, so stepping is instant'
assert 'got.current.set(id,x)' in d,'a saved status updates the cache, so stepping back shows it'
print('Passed: the finding dialog steps through its list with arrows and Left/Right, without closing.')
