"""0.14: select several assessments in the list and archive (or restore) them in one action."""
import pathlib
R=pathlib.Path(__file__).resolve().parents[1]
src=(R/'frontend'/'src'/'main.jsx').read_text();css=(R/'frontend'/'src'/'style.css').read_text()
al=src[src.index('function AssessmentList('):src.index('const SAFETY=')]
assert '[selected,setSelected]=useState([])' in al and 'Promise.allSettled(' in al
assert "(archived?'/restore':'/archive')" in al and "'X-CSRF-Token':user.csrf" in al
assert 'aria-label="Select all assessments"' in al and 'className="bulk-bar' in al and 'Archive selected' in al and 'Restore selected' in al
assert "disabled={['running','queued'].includes(j.status)}" in al,'a running assessment cannot be archived'
assert "className={'job-select-row'" in al and '.bulk-bar{' in css and '.row-check{' in css
print('Passed: assessments can be archived or restored several at a time.')
