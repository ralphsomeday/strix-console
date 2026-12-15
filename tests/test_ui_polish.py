"""0.14.2 owner review: provider notes span the form; side-by-side panels share a top edge; a soft focus ring (no
square box); the Overview environment row is name + one quiet meta line (no badge between words); the sidebar collapse
and the Copilot drawer move in and out; plans edit the Strix agent's skills and source repository."""
import pathlib,re,sys
R=pathlib.Path(sys.argv[1]) if len(sys.argv)>1 else pathlib.Path(__file__).resolve().parents[1]
src=(R/'frontend/src/main.jsx').read_text();css=(R/'frontend/src/style.css').read_text()
conn=src[src.index('<div className="settings-two conn-fields">'):]
assert conn.index("{provider==='anthropic'&&<p className=\"provider-note\">")>conn.index('</label></div>'),'provider notes sit below both fields, full width'
assert '.workspace-content .connections-layout>section.panel+section.panel{margin-top:0}' in css,'no stacked-panel gap inside a row'
assert 'outline-offset:4px' not in css and ':focus:not(:focus-visible){outline:none}' in css,'soft focus ring, nothing on click'
env=src[src.index('className="overview-envs"'):][:1200]
assert 'className="env-meta"' in env and "className={'badge '" not in env and 'status-dot' in env,'quiet meta line'
assert 'document.startViewTransition' in src and 'onClick={toggleSidebar}' in src
rm=css[css.rindex('@media (prefers-reduced-motion: reduce){'):]
assert '.copilot-slot:not(.open) .copilot-drawer{opacity:0}' in rm and '::view-transition-group(sidebar),::view-transition-group(workspace){animation:none}' in rm,'reduced motion fades instead of popping'
assert '.copilot-slot.open .copilot-drawer{transition:transform' in css,'the drawer slides in on every open, not only the first'
plan=src[src.index('function PlanEditor('):];plan=plan[:plan.index('\nfunction ')]
assert '<SkillPicker' in plan and "/api/strix/skills" in plan and 'setRepository' in plan,'plans edit skills and source'
print('Passed: settings layout, focus ring, overview meta line, motion and plan agent options.')
assert 'Private-team preview' not in src,'no page footer: the version lives at the bottom of the sidebar'
ed=src[src.index('function EnvironmentEditor('):];ed=ed[:ed.index('\nfunction ')]
assert '<EnvPersonas' in ed and 'Create a new persona' in src[src.index('function EnvPersonas('):src.index('function EnvironmentEditor(')],'the environment dialog picks or creates personas itself'
assert 'p>svg:first-child{display:inline-block' in css,'icons sit inline with their text'
assert 'personas.length?setPersonaFor(e):setCreatingPersona(e)' in src and 'Every persona in this workspace already signs in here' in src,'the picker explains when there is nothing to copy'
fd=src[src.index('function FindingDetail('):];fd=fd[:fd.index('\nfunction ')]
assert 'Open assessment' in fd and '<InlineMd text={det.description}/>' in fd,'findings link back to their assessment and render light Markdown'
assert 'dangerouslySetInnerHTML' not in src[src.index('function InlineMd('):src.index('function FindingDetail(')]
assert "aria-checked={status===k} className={status===k?'on':''}" in src,'the chosen status is highlighted (the switch styles .on)'
assert 'className="finding-note"' in src and '.finding-note{min-height:132px' in css
assert '.table-label,.bulk-bar{height:48px;min-height:48px;padding:0' in css,'selecting rows does not push the list down'
assert 'use_history:useHistory' in src and 'Brief the agent on earlier findings' in src,'plans can turn the history brief off'
# 0.14.6: Copilot works while a dialog is open, and can pick a plan's skills
cop=(R/'frontend/src/copilot-tools.js').read_text()+(R/'frontend/src/copilot.jsx').read_text()
assert 'body:has(.copilot-slot.open) .modal-backdrop' in css and '.copilot-drawer{z-index:75}' in css and '.copilot-fab{z-index:70}' in css,'Copilot sits above dialogs, which move aside'
assert "closest?.('.copilot-drawer')" in src,'Escape typed in Copilot does not close the dialog'
plan_fill=cop[cop.index("name:'fill_plan_form'"):cop.index("name:'fill_persona_form'")]
assert 'skills:' in plan_fill and 'use_history:' in plan_fill and 'repository:' in plan_fill,'Copilot can set skills, source and the history switch'
pe=src[src.index('function PlanEditor('):]
pe=pe[:pe.index('\nfunction ')]
assert 'available_skills:' in pe and 'Array.isArray(a.skills)' in pe and 'typeof a.use_history' in pe,'the plan form shares and accepts them'
assert 'copyName(p.name,plans.map(x=>x.name))' in src and '<Copy size={13}/>Duplicate' in src,'plans can be duplicated'
assert "'Copy of '+plan.copied_from" in src
assert '<div className="live-meters"><RaiseBudget' in src and '.live-meters{display:grid' in css,'budget and steps share a row'
# 0.14.8: no empty usage strip during a scan (model in the line under the title); version visible in the collapsed sidebar; personas grouped per environment
assert "{!live&&<UsageLine job={job} sev={sevOf(job,map)}/>}" in src and 'className="live-model"' in src
assert '.sidebar.collapsed .app-version .version-short{display:inline}' in css
assert 'className="persona-groups"' in src and 'personaCard(p,true)' in src and '{grouped?null:p.environment?' in src
assert '<div className="name-logo-row"><label className="name-field">' in src and '.sidebar.collapsed .sidebar-bottom small:not(.app-version){display:none}' in css,'logo beside the name; version stays visible when collapsed'
# 0.14.9: the live steps list fades its top edge (no half-cut row sliver) and its header sits tight on one line
assert '.live-steps.live-steps-pinned{height:360px;max-height:none;mask-image:linear-gradient(to bottom,transparent 0,#000 28px)' in css,'fade the clipped top row'
assert '.steps-head .hint{margin:0;line-height:1.4}' in css and '.steps-head{display:flex;align-items:center;justify-content:space-between;margin:2px 0 4px}' in css
# 0.14.9: an external link keeps its arrow icon on the same line as its last word
assert 'a[target="_blank"]:has(> svg){white-space:nowrap}' in css,'link arrows never wrap alone'
# 0.14.9: execution output is closed by default (like Run configuration) and can be copied
assert 'function ExecutionOutput(' in src and '<details className="panel run-config output-panel" onToggle=' in src and "navigator.clipboard?.writeText(job.log||'')" in src,'collapsed output with a copy button'
assert '<section className="panel"><div className="panel-heading"><h2>Execution output</h2>' not in src
# 0.14.9: a logo upload gives up after 30 s with a clear message instead of spinning forever
assert "signal:AbortSignal.timeout(30000)" in src and "The upload didn’t finish. Try again." in src
# 0.14.9: a connection says where it is available; pickers offer only the ones available in this workspace
assert '<fieldset className="scope-field"><legend>Available in</legend>' in src and "available_in:scope,workspaces:scope==='selected'?scopeIds:[]" in src
assert src.count("then(l=>setConns(l.filter(c=>c.available_here!==false)))")==2 and 'all.filter(c=>c.available_here!==false)' in (R/'frontend/src/copilot.jsx').read_text()
assert ' ↗</a>' not in src,'text arrows use a no-break space'
assert '.live-panel>.steps-head+.live-steps{margin-top:-10px}' in css,'the panel gap does not separate the steps header from its list'
