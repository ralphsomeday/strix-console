"""0.9.1: the details page shows how an assessment was run; Duplicate copies all of it; live chips never stretch."""
import sys,pathlib,re
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from app.common import ScanInput
assert ScanInput(target='https://a.example',budget_usd=1,goal='roles').goal=='roles'
assert ScanInput(target='https://a.example',budget_usd=1).goal is None
try:ScanInput(target='https://a.example',budget_usd=1,goal='x'*50);raise AssertionError('long goal accepted')
except ValueError:pass
src=(R/'frontend/src/main.jsx').read_text();css=(R/'frontend/src/style.css').read_text()
assert 'function RunConfiguration(' in src and '<RunConfiguration job={job}/>' in src and 'Run configuration' in src
dup=re.search(r'state=\{\{copy:\{([^}]*)\}\}\}',src).group(1)
for k in ['targets','instructions','skills','max_turns','llm_connection_id','goal','mode','budget_usd','timeout_minutes','repository']:assert k in dup,k
assert 'goal:goalId' in src
assert '.live-panel{margin-bottom:18px;padding:18px 20px;display:flex;flex-direction:column' in css
assert re.search(r'\.live-chips\{[^}]*align-items:flex-start',css)
assert 'function useFollow(' in src and 'scrollTop=' in src,'the step list follows new steps unless the reader scrolled up'
print('Passed: run configuration shown and duplicated in full; live chips and steps keep their size.')
# 0.9.2: an agent's status ("waiting") must never pick up page-level classes; no desktop top bar; Duplicate in the heading
assert 'className="waiting"' not in src and not re.search(r'(^|[}\s])\.waiting[{ .]',css),'full-page class renamed to .waiting-screen'
assert "'chip agent agent-'+a.status" in src
assert '<span className="breadcrumb">' not in src and 'account-control sidebar-account' in src
assert '<Link className="button subtle" to="/app/new"' in src.split('<div className="heading-side">')[1].split('<MoreMenu')[0]
print('Passed: agent chips isolated from page classes; account in the sidebar; Duplicate beside the status.')
