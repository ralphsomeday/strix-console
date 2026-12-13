"""0.13.3: live lists never move the page. The step list and the execution output are fixed-height panes that scroll
themselves; an Auto-scroll switch per pane follows the newest line, turns off when you scroll up and back on at the end."""
import pathlib
R=pathlib.Path(__file__).resolve().parents[1]
src=(R/'frontend'/'src'/'main.jsx').read_text();css=(R/'frontend'/'src'/'style.css').read_text()
assert 'function useFollow(' in src and 'function FollowToggle(' in src
live=src[src.index('function LiveProgress('):src.index('\n',src.index('function LiveProgress('))]
assert 'useFollow(' in live and '<FollowToggle' in live and 'stickRef' not in live
assert "className={'live-steps'+(phase==='running'?' live-steps-pinned':'')}" in live
out=src[src.index('function ExecutionOutput('):src.index('\n',src.index('function ExecutionOutput('))]
assert 'ref={output.ref}' in out and 'onScroll={output.onScroll}' in out and '<FollowToggle f={output}/>' in out
assert '<ExecutionOutput job={job} live={live} output={output}/>' in src,'the page still owns the follow state'
assert '.live-steps.live-steps-pinned{height:360px' in css and 'overflow-anchor:none' in css and '.terminal-output{' in css and '.follow-toggle{' in css
print('Passed: live panes scroll themselves with an Auto-scroll switch and never move the page.')
