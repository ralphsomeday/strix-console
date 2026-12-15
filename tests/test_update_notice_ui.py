"""0.18.0: a newer release is announced in two fixed places, so nothing on the page moves when it arrives."""
import pathlib, re
R = pathlib.Path(__file__).resolve().parents[1]
main = (R / 'frontend/src/main.jsx').read_text()
css = (R / 'frontend/src/style.css').read_text()

assert "request('/api/updates')" in main and main.count("request('/api/updates')") == 1, 'one request per page load, shared'
assert 'function useUpdate()' in main
# Sidebar footer, every page: on the version's own line, so the footer keeps its height (nothing above it moves).
assert '<SidebarVersion/>' in main and 'function SidebarVersion()' in main
side = re.search(r'function SidebarVersion\(\)\{.*?\n', main).group(0)
assert '<small className="app-version">' in side and 'v{u.latest} available' in side and side.count('<UpdateLink u={u}') == 2
# 0.19.0: UpdateLink is the GitHub link (new tab, arrow) until release notes arrive, then it opens What's new.
link = re.search(r'function UpdateLink\(.*?\n', main).group(0)
assert 'href={u.notes_url} target="_blank" rel="noreferrer" aria-label={label}' in link and '<ArrowUpRight' in link
assert "label={'Strix Console '+u.latest+' is available'}" in side, 'the collapsed sidebar keeps a named link'
assert 'Strix Console · UI v{version}' in side, 'without an update the line reads as before'
assert '<div className="update-link"' not in main and '<UpdateLink u={u} className="update-link"' in side, 'no extra line under the version: the notice is inline in the version line'
# Settings heading: next to the version, what is new and how to update.
head = re.search(r'<span className="version-label">.*?</span>', main).group(0)
assert '<UpdateNote/>' in main and 'function UpdateNote()' in main
note = re.search(r'function UpdateNote\(\)\{.*?\n', main).group(0)
assert 'available' in note and 'How to update' in note and 'u.how_to_url' in note and '<UpdateLink u={u}' in note
assert 'className="update-how"' in note, 'the second link can be dropped on narrow screens'
assert re.search(r'\.version-label\{[^}]*white-space:nowrap[^}]*\}', css), 'the Settings version line never wraps, so the tabs below never move'
assert '<span className="version-label"><span className="version-current">UI v{version}</span><UpdateNote/></span>' in main
assert '@media (max-width:480px){.version-label:has(.update-note) .version-current,.update-sep{display:none}}' in css, 'on a phone the line says there is an update, not the old version'
assert '<span className="update-long">v{u.latest} available</span><span className="update-short">Update</span>' in note and '.update-short{display:none}' in css and '.update-long{display:none}.update-short{display:inline}.version-label{flex-shrink:0}' in css, 'a phone has room for one word'
assert re.search(r'@media \(max-width:1100px\)\{\.update-how\{display:none\}\}', css)
assert 'if(!u||!u.available)return null' in note and 'u&&u.available?' in side, 'nothing shows when there is no update or the check failed'
for c in ('.update-link', '.update-note'):
    assert c in css, c
assert re.search(r'\.update-link\{[^}]*white-space:nowrap', css), 'the arrow stays with its words'
assert '.app-version{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}' in css, 'a long version number never wraps to a second line'
assert not re.search(r'\.update-link\{[^}]*(display:flex|margin)', css), 'the link is inline in the version line'
# Copilot sees what Settings shows.
assert "useCopilotDetail('console_update',upd&&upd.available?{running:upd.current,latest:upd.latest,how_to_update:upd.how_to_url," in main
print('Passed: update shown under the sidebar version and in the Settings heading, no layout shift, Copilot told.')
