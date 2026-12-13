"""0.13.3: limits are safety rails, so the operator sees them. A running scan shows each agent's steps against the
steps-per-agent limit and warns near it (and near the time limit); a finished scan says which limit ended it and offers a
follow-up with higher limits. Deeper focuses start with more steps."""
import pathlib
R=pathlib.Path(__file__).resolve().parents[1]
src=(R/'frontend'/'src'/'main.jsx').read_text();css=(R/'frontend'/'src'/'style.css').read_text()
live=src[src.index('function LiveProgress('):src.index('\n',src.index('function LiveProgress('))]
assert '<StepsBar agents={p?.agents||[]} max={job.max_turns||500}' in live and "a.steps!=null" in live,'live steps per agent'
assert 'function StepsBar(' in src and '>=.8*max' in src and 'Steps can’t be raised during a scan' in src
assert 'Time is nearly up' in live
assert 'function limitsHit(' in src and "job.status==='timed_out'" in src and '>=.97*job.budget_usd' in src and 'a.steps>=job.max_turns' in src
assert 'function EndedEarly(' in src and '<EndedEarly job={job} map={map}/>' in src and 'Follow-up with higher limits' in src
assert "{id:'roles'" in src and 'turns:800' in src and 'turns:150' in src and 'if(g.turns)setTurns(' in src
assert 'name="max_turns" type="number"' in src and 'value={turns}' in src.split('function NewAssessment(')[1].split('function ')[0],'steps follow the focus'
assert 'steps per agent ·' in src
assert '.steps-bar{' in css and '.ended-early{' in css
print('Passed: steps and limits are visible during and after a scan, with a follow-up at higher limits.')
