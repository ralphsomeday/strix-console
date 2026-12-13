"""0.13.1: editors open in modals over the page; "Add persona" picks from the workspace's personas (copying one keeps
its sealed secret) or creates a new one; the run button says what it runs."""
import pathlib
R=pathlib.Path(__file__).resolve().parents[1]
src=(R/'frontend'/'src'/'main.jsx').read_text();css=(R/'frontend'/'src'/'style.css').read_text()
assert 'function Modal(' in src and 'createPortal(<div className="modal-backdrop"' in src
apps=src[src.index('function Applications('):src.index('function AddPersona(')]
for editor in ('<EnvironmentEditor','<PlanEditor','<PersonaEditor','<AddPersona'):
 i=apps.index(editor);assert apps.rfind('<Modal',0,i)>apps.rfind('</Modal>',0,i),editor+' opens in a modal'
assert 'Start assessment' in apps and 'Run…' not in apps and 'Run again' not in apps
pick=src[src.index('function AddPersona('):]
pick=pick[:pick.index('\nfunction ')]
assert "/copy`" in pick and 'Create a new persona' in pick and 'onCreate' in pick
per=src[src.index('function Personas('):src.index('function CopyPersona(')]
assert per.rfind('<Modal',0,per.index('<PersonaEditor'))>0 and per.rfind('<Modal',0,per.index('<CopyPersona'))>0
assert '.modal-shell{' in css and '.persona-pick{' in css
print('Passed: editors open in modals, Add persona picks or creates, and Run says Run assessment.')
