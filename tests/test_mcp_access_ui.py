"""0.24.0: the Claude card: access level with one line each, the weekly limit and the confirmation for "runs", Change access,
what it used, recent changes with old and new values; and a schedule under Claude's key says so."""
import pathlib, re
R = pathlib.Path(__file__).resolve().parents[1]
main = (R / 'frontend/src/main.jsx').read_text(); css = (R / 'frontend/src/style.css').read_text()


def fn(name):
    i = main.index(f'function {name}('); return main[i:main.index('\nfunction ', i + 10)]


card, fields, access, revoke, changes = (fn(n) for n in ('ClaudeCard', 'AccessFields', 'ChangeAccess', 'RevokeKey', 'ClaudeChanges'))
for level in ('findings', 'setup', 'runs'):
    assert f"id:'{level}'" in main[main.index('const ACCESS_LEVELS='):main.index('function AccessFields(')]
assert 'type="radio"' in fields and '<legend' in fields and 'type="number"' in fields and 'type="checkbox"' in fields
assert "I’m allowed to have this workspace’s allowed hosts tested, including hosts added later" in fields and 'hosts.join' in fields, "today's hosts are listed"
assert '<AccessFields' in card and '<AccessFields' in access, 'create and change ask the same way'
assert "weekly_limit:'10'" in main, 'the limit is prefilled'
assert "'/access'" in access and 'stop_runs' in access and "method:'PUT'" in access
assert 'can give it more access' in access, 'someone else can only lower it, and reads why'
assert 'stop_runs=true' in revoke and 'k.schedules' in main and 'RunsEnd' in revoke and 'RunsEnd' in access, 'the dialogs name the schedules that stop'
assert 'used in the last 7 days' in card and 'Change access' in card and 'ACCESS_LABEL[k.level]' in card
assert 'refresh' in access.lower(), "Claude may still show the connector's old tools"
assert "'/api/integrations/mcp/changes'" in changes and 'Recent changes' in changes and 'c.old' in changes and 'c.new' in changes
assert 'It can’t start assessments, accept risks' not in main, 'the old note is no longer true for every key'
assert 'claude_key' in fn('ScheduleList') and 'claude_key' in fn('ScheduleDialog')
assert "t.kind==='claude'" in fn('TriggerLine')
assert '.access-level' in css and '.source-tag.claude' in css and re.search(r'\.mcp-changes', css)

assert "call('open','/api/integrations')" in card, 'the dialogs open with what runs now, not what ran when the page loaded'
assert 'what Claude changes' in fn('SlackCard') and 'skipped' in fn('SlackCard')

# The reports say how the run started.
import sys; sys.path.insert(0, str(R))
from app.agent_report import source_line, _meta
from app.report_pdf import _cover_html
assert source_line({}) == 'Manual' and source_line({'trigger': {'kind': 'claude', 'runs_as': 'Alex'}}) == 'Claude (key of Alex)'
assert source_line({'trigger': {'kind': 'schedule', 'schedule_name': 'Nightly'}}) == 'Schedule: Nightly' and source_line({'trigger': {'kind': 'ci'}}) == 'CI'
job = {'id': 'a', 'status': 'completed', 'trigger': {'kind': 'claude', 'runs_as': 'Alex'}, 'targets': ['http://x/'], 'budget_usd': 1}
assert '| Started by | Claude (key of Alex) |' in _meta(job) and 'Claude (key of Alex)' in _cover_html(job)
print('Passed: the Claude card sets levels and limits and shows what Claude changed.')
