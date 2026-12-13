"""Regression (0.13.3): /api/jobs returns workspace as {id, name}; the Queue page printed the object and React crashed
(error #31). Every place that shows a job's workspace prints its name."""
import pathlib,re
R=pathlib.Path(__file__).resolve().parents[1]
src=(R/'frontend'/'src'/'main.jsx').read_text()
q=src[src.index('function AssessmentQueue('):src.index('\nfunction ',src.index('function AssessmentQueue('))]
assert '{job.workspace}' not in q and 'workspaceName(job.workspace)' in q,'Queue must print the workspace name'
assert "const workspaceName=w=>" in src
assert not re.search(r'\{(job|j)\.workspace\}',src),'no other place renders the workspace object'
print('Passed: the Queue page prints workspace names, not objects.')
