"""0.17.3: questions before an action use the Console's own dialog, never the browser's confirm, alert or prompt."""
import pathlib,re,sys
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
src={p.name:p.read_text() for p in (R/'frontend/src').glob('*.js*')}
for name,text in src.items():
    assert not re.search(r'\b(window\.)?(confirm|alert|prompt)\(',text),f'{name} opens a browser dialog'
c=src['confirm.jsx'];main=src['main.jsx'];cop=src['copilot.jsx'];css=(R/'frontend/src/style.css').read_text()
assert 'export function ask(' in c and 'export function ConfirmHost(' in c and 'role="alertdialog"' in c
assert "e.key==='Escape'" in c and 'stopPropagation' in c,'Escape cancels only the question, not the dialog underneath'
assert '<ConfirmHost/>' in main and "from './confirm.jsx'" in main and "from './confirm.jsx'" in cop
assert main.count('await ask({')>=6 and 'await confirmFirst({' in cop
assert '.confirm-backdrop{z-index:90}' in css,'the question sits above Copilot (z-index 75), which can ask too'
assert 'Never use the browser' in (R/'docs/ui-guidelines.md').read_text()
print('Passed: every confirmation is an in-app dialog; no browser confirm, alert or prompt.')
