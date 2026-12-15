"""0.19.0: the update notice opens a What's new dialog with the notes of every newer release, then how to update."""
import pathlib, re
R = pathlib.Path(__file__).resolve().parents[1]
main = (R / 'frontend/src/main.jsx').read_text()
css = (R / 'frontend/src/style.css').read_text()
fn = lambda name: re.search(r'function ' + name + r'\(.*?\n', main).group(0)

# One component decides: with release notes it is a button that opens the dialog, without them (older server, GitHub
# answered nothing) it stays the link to GitHub it was in 0.18.
link = fn('UpdateLink')
assert 'u.releases?.length' in link and 'href={u.notes_url}' in link and 'target="_blank" rel="noreferrer"' in link
assert '<button type="button"' in link and 'aria-haspopup="dialog"' in link and 'setOpen(true)' in link
assert '<Suspense fallback={null}><WhatsNew u={u} onClose={()=>setOpen(false)}/></Suspense>' in link, 'the dialog appears once, at full size, never as a loading box that then grows'
assert link.count('<ArrowUpRight') == 1 and link.index('<ArrowUpRight') < link.index('<button'), 'only the outside link gets the arrow'
# Both places use it: the sidebar (long and collapsed) and the Settings heading.
side, note = fn('SidebarVersion'), fn('UpdateNote')
assert side.count('<UpdateLink ') == 2 and note.count('<UpdateLink ') == 1, 'every notice opens the dialog'
assert 'href={u.notes_url}' not in side and 'href={u.notes_url}' not in note
assert 'How to update' in note and 'u.how_to_url' in note, 'the Settings heading keeps its direct guide link'

# The dialog: the Console's own Modal, one section per newer version, notes as safe Markdown, then how to update.
dlg = fn('WhatsNew')
assert "<Modal label={'What’s new since v'+u.current}" in dlg and 'What’s new since v{u.current}' in dlg
assert 'u.releases.map(r=>' in dlg and 'key={r.version}' in dlg and 'v{r.version}' in dlg and 'dateTime={r.date}' in dlg
assert '<ReleaseNotes text={r.notes}/>' in dlg and 'No notes were written for this release.' in dlg
assert 'href={r.url}' in dlg and 'Read on GitHub' in dlg
assert 'How to update' in dlg and 'Console, Worker, Keycloak and Bootstrap' in dlg and 'no assessment is running' in dlg and 'href={u.how_to_url}' in dlg
assert 'onClick={onClose}' in dlg and '<X size={14}/>Close' in dlg
assert "const ReleaseNotes=lazy(()=>import('./markdown-view.jsx'))" in main, 'the same text-only renderer as Copilot, loaded only when opened'
assert '<Suspense' not in dlg and 'Loading the notes' not in dlg
assert 'dangerouslySetInnerHTML' not in dlg

# Looks like the link it replaces, and the release sections are readable.
assert re.search(r'\.update-open\{[^}]*background:none[^}]*border:0[^}]*padding:0[^}]*font:inherit[^}]*cursor:pointer', css)
assert '.whats-new-release' in css and '.whats-new-how' in css
# A code block in notes (or a Copilot answer) is as tall as its code: the worker console's 220px minimum is for pre outside .md.
assert re.search(r'\.md pre\{[^}]*min-height:0', css), 'markdown code blocks are not 220px tall'
assert re.search(r'\.whats-new-how ol\{[^}]*list-style:decimal', css), 'the update steps are numbered'
# The dialog opens at its full size: the notes renderer is fetched when the notice appears, not when it is clicked.
assert "useEffect(()=>{if(u.releases?.length)import('./markdown-view.jsx')},[u.releases?.length])" in link

# Copilot can answer "what's new" from the same notes.
assert "useCopilotDetail('console_update',upd&&upd.available?{running:upd.current,latest:upd.latest,how_to_update:upd.how_to_url,releases:upd.releases}:undefined)" in main
print('Passed: update notice opens What’s new with each newer release’s notes and the update steps; falls back to the GitHub link.')
