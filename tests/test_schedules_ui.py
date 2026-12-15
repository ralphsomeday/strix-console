"""0.15.0: schedules on the Applications page, the schedule dialog with its CI trigger, and how scheduled runs read."""
import pathlib
R=pathlib.Path(__file__).resolve().parents[1]
src=(R/'frontend'/'src'/'main.jsx').read_text();css=(R/'frontend'/'src'/'style.css').read_text()
for s in ['function ScheduleList(','function ScheduleDialog(','function TriggerLine(',"'/api/schedules/'","'/token'",
          'Runs as you, on your default connection in this workspace',"Schedules can't use repository plans yet",'new since the last run',
          'Use the updated plan',"name:'turn_off_schedule'","name:'resume_schedule'","It won't be shown again",'Create CI token','Rotate token',
          'Turn off CI trigger','Delete schedule','<TriggerLine job={job}/>','<TriggerLine job={j} tagged/>',"useCopilotView('applications'",
          "params.get('ids')",'Show all open findings']:
    assert s in src,s
assert 'Array.isArray(l)?l:[]' in src,'one odd answer never blanks the page'
assert 'token_hash' not in src,'the hash never reaches the browser'
app=src[src.index('function Applications('):src.index('\nfunction ',src.index('function Applications('))]
cv=app[app.index("useCopilotView('applications'"):app.index('useCopilotActions(',app.index("useCopilotView('applications'"))]
assert 'token' not in cv.replace('ci_trigger:s.has_token',''),'no token fields in what Copilot sees'
assert '.schedule-row{' in css and '.switch{' in css and 'transition:transform .15s' in css
dlg=src[src.index('function ScheduleDialog('):src.index('\nfunction ',src.index('function ScheduleDialog('))]
# Final review 3: a target, persona or plan that left the environment can't strand the form (no chip to untick, Save 422 forever)
assert '.filter(t=>environment.targets.includes(t))' in dlg and '.filter(id=>(environment.personas||[]).includes(id))' in dlg
assert 'schedulable.some(p=>p.id===s.plan_id)?s.plan_id:' in dlg
# Final review 4: every action in the dialog refreshes the list behind it
assert 'onChanged?.()' in dlg and 'onChanged={()=>loadSchedules(apps||[])}' in src
print('Passed: Schedules on environments, the schedule dialog with a one-time CI token, trigger and new-since lines.')
