"""0.14 layout: the sidebar collapses to an icon rail and remembers it; Copilot opens from a floating button at the top right,
not from a header row, and slides in and out; a new workspace is created in a modal, not inside the cramped dropdown."""
import pathlib,re
R=pathlib.Path(__file__).resolve().parents[1]
src=(R/'frontend'/'src'/'main.jsx').read_text();css=(R/'frontend'/'src'/'style.css').read_text()
ws=src[src.index('function Workspace('):src.index('function Notice(')]
header=ws[ws.index('<header>'):ws.index('</header>')]
assert 'copilot' not in header.lower(),'no Copilot button in the header row'
assert 'className="copilot-fab pressable"' in ws and "localStorage.setItem('strix-sidebar'" in ws and "' collapsed'" in ws
assert 'className="icon-button sidebar-collapse"' in ws and 'PanelLeftOpen' in ws and 'PanelLeftClose' in ws
assert ws.count('<span className="nav-text">')==8,'every sidebar link keeps its label for the expanded rail and the tooltip'
assert "copilot-slot'+(copilot?' open':'')" in ws and 'inert={!copilot' in ws,'the panel stays mounted so it can slide out, and is inert while hidden'
assert '<CopilotPanel' in ws and '<Suspense' in ws
sw=src[src.index('function WorkspaceSwitcher('):src.index('function DeleteWorkspace(')]
assert 'createPortal(' in sw and 'role="dialog"' in sw and 'aria-modal="true"' in sw and '<small>Switch or create</small>' in sw
assert 'workspace-new' not in sw,'the create form left the dropdown'
assert "plural(w.applications,'app')" in sw
for rule in ('.copilot-fab{','.copilot-slot:not(.open) .copilot-drawer{','.sidebar.collapsed{','.modal-backdrop{','.sidebar.collapsed nav a:hover .nav-text'):
 assert rule in css,rule
assert re.search(r'@media\(min-width:751px\)\{\.workspace-shell>header\{display:none\}',css),'no empty header band on desktop'
nav=ws[ws.index('<nav'):ws.index('</nav>')]
order=[nav.index('nav-text">'+n) for n in ('Applications','Personas','Assessments','Queue','Settings')]
assert order==sorted(order),'setup order: applications, then personas, then assessments'
assert 'function Help(' in src and 'role="tooltip"' in src and src.count('<Help>')>=5 and '.help-tip:hover>[role=tooltip]' in css
print('Passed: collapsible sidebar, floating Copilot button with a sliding panel, and a roomy new-workspace modal.')
