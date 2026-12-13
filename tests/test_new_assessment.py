"""0.13.2: New assessment starts from what you test. Pick an application's environment (its targets and personas fill in,
Strix signs in as the ticked personas), then a saved plan or a focus recommended from the environment, or ask the Copilot.
A one-off URL stays possible. Start assessment on an environment opens this same page."""
import pathlib
R=pathlib.Path(__file__).resolve().parents[1]
src=(R/'frontend'/'src'/'main.jsx').read_text();cop=(R/'frontend'/'src'/'copilot.jsx').read_text();css=(R/'frontend'/'src'/'style.css').read_text()
na=src[src.index('function NewAssessment('):src.index('function ',src.index('function NewAssessment(')+20)]
assert "useState(()=>loc.state?.environment" in na and "request('/api/applications')" in na and "request('/api/plans')" in na
assert 'aria-label="What to test"' in na and 'One-off URL' in na and 'An environment' in na
assert "`/api/environments/${envId}/run`" in na and 'run_config:planId?undefined:' in na,'an environment run uses a saved plan or the focus chosen here'
assert "p.environment?.id===envId" in na,'only the environment\'s personas are offered, ticked by default'
assert "recommendedGoal(" in src and "const recommendedGoal=n=>n>=2?'roles':'full'" in src
assert 'Recommended' in na and 'Ask Copilot' in na and "openCopilot(`" in na
assert "useCopilotForm('plan'" in na and 'environment:env?' in na,'the copilot sees the environment and can fill the focus'
apps=src[src.index('function Applications('):src.index('function AddPersona(')]
assert "navigate('/app/new',{state:{environment:e.id}})" in apps and '<RunDialog' not in apps and 'function RunDialog(' not in src
assert 'ask={copilotAsk}' in src and "typeof text==='string'" in src and 'ask?.id' in cop
assert '.source-switch{' in css
print('Passed: New assessment starts from an environment, recommends a focus, can ask the Copilot, and keeps one-off URLs.')
