"""0.16.0: Slack and Linear cards in Settings → Integrations, the Linear line and button on a finding, the key chip on rows."""
import pathlib, re
R = pathlib.Path(__file__).resolve().parents[1]
src = (R / 'frontend' / 'src' / 'main.jsx').read_text()
css = (R / 'frontend' / 'src' / 'style.css').read_text()


def fn(name):
    start = src.index('function ' + name + '(')
    end = src.find('\nfunction ', start + 1)
    return src[start:end if end > 0 else None]


for s in ['function SlackCard(', 'function LinearCard(', 'function LinearLine(', "'/api/integrations'", "'/api/integrations/slack/test'",
          "'/api/integrations/linear/teams'", 'Send test message', 'Create Linear issue', 'Include steps to reproduce',
          "Status from Linear isn't synced", 'Needs reconnecting', 'Also moves', 'Fix confirmed by the run of',
          "name:'create_linear_issue'", '<SlackCard', '<LinearCard', '<LinearLine', 'linear-chip', 'https://linear.app/settings/account/security', 'Personal API keys']:
    assert s in src, s
for name in ('SlackCard', 'LinearCard'):
    body = fn(name)
    assert 'type="password"' in body and 'autoComplete="off"' in body, name + ': secrets are write-only fields'
    assert 'ConfirmDialog' in body or 'confirm' in body.lower(), name + ': disconnect asks first'
    assert '<IntegrationState' in body, name + ': the card says its state in words'
state = fn('IntegrationState')
assert 'last_error' in state and 'last_ok' in state and 'Needs reconnecting' in state and 'last delivered' in state
# Copilot never sees secrets or the Slack URL
for view in re.findall(r"useCopilotView\([^)]*\)", src):
    assert 'api_key' not in view and 'hooks.slack.com/services/T' not in view and 'webhook_secret' not in view, view
assert 'linear_issue:d.linear?.key' in src, 'Copilot sees the issue key only'
line = fn('LinearLine')
assert 'linear_available' in line and 'synced' in line
assert '.linear-line' in css and '.linear-chip' in css and '.integration-card-state' in css
print('Passed: Slack and Linear cards with write-only secrets, Linear line, button and row chip, Copilot without secrets.')
