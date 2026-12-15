"""0.20.3: Copilot's page actions reached the browser with empty arguments ("What Copilot sent: {}").

Root cause: propose_page_action declared `args` as a bare {"type": "object"}. Before an OpenAI-compatible model (such as
the Vercel AI Gateway) sees a tool, pydantic-ai closes every object schema; a bare object became
{"type": "object", "properties": {}, "additionalProperties": false}, an object that may contain nothing, so a model
that follows its schema can only send {}.

This runs every tool the browser gives Copilot (frontend/src/copilot-tools.js) through the real AG-UI and pydantic-ai
path against a fake OpenAI-compatible gateway on this machine, and checks that:
- no parameter reaches the model as a closed, empty object;
- a set_finding_statuses proposal sent by the model reaches the browser whole and is read into finding updates.
Needs Node and the Python requirements, no database and no network."""
import json, os, pathlib, subprocess, sys, threading, http.server
os.environ.setdefault('PYDANTIC_AI_NO_BANNER', '1')
R = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(R))

def node(js):
    return json.loads(subprocess.run(['node', '--input-type=module', '-e', js], cwd=R, capture_output=True, text=True, check=True).stdout)

tools = node("import {TOOLS} from './frontend/src/copilot-tools.js';console.log(JSON.stringify(TOOLS))")
assert {t['name'] for t in tools} >= {'propose_page_action', 'navigate_to', 'fill_plan_form'}, [t['name'] for t in tools]

UPDATES = [{'id': 'F-1', 'status': 'fixed', 'note': 'Locked the bucket'}, {'id': 'F-6', 'status': 'accepted', 'note': 'By design'}]
CALL = {'name': 'set_finding_statuses', 'why': 'Apply the agent reply', 'args': json.dumps({'updates': UPDATES})}
SEEN = []

class Gateway(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(s):
        SEEN.append(json.loads(s.rfile.read(int(s.headers['content-length']))))
        s.send_response(200); s.send_header('content-type', 'text/event-stream'); s.end_headers()
        def chunk(delta, finish=None):
            body = {'id': 'x', 'object': 'chat.completion.chunk', 'created': 0, 'model': 'm', 'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}
            s.wfile.write(b'data: ' + json.dumps(body).encode() + b'\n\n')
        if len(SEEN) == 1:  # the model proposes the action, its arguments streamed in pieces as real gateways do
            text = json.dumps(CALL)
            chunk({'role': 'assistant', 'tool_calls': [{'index': 0, 'id': 'call_1', 'type': 'function', 'function': {'name': 'propose_page_action', 'arguments': ''}}]})
            for i in range(0, len(text), 37):
                chunk({'tool_calls': [{'index': 0, 'function': {'arguments': text[i:i + 37]}}]})
            chunk({}, 'tool_calls')
        else:
            chunk({'role': 'assistant', 'content': 'ok'}); chunk({}, 'stop')
        s.wfile.write(b'data: [DONE]\n\n')

gateway = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Gateway)
threading.Thread(target=gateway.serve_forever, daemon=True).start()

from app import copilot
from pydantic_ai.ui.ag_ui import AGUIAdapter
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

# The same model class build_model() returns for an OpenAI-compatible connection, pointed at the fake gateway.
model = copilot.build_model({'provider': 'openai', 'model': 'openai/gpt-test'}, 'test-key')
model._provider._client.base_url = f'http://127.0.0.1:{gateway.server_port}/v1/'
deps = copilot.Deps(subject='s', workspace_id='w', hosts=[], budget_ceiling=10, max_minutes=60, max_turns=100)

async def endpoint(request):
    return await AGUIAdapter.dispatch_request(request, agent=copilot.agent, model=model, deps=deps)

run = {'threadId': 't', 'runId': 'r', 'state': {}, 'context': [], 'forwardedProps': {}, 'tools': tools,
       'messages': [{'id': 'u1', 'role': 'user', 'content': 'F-1 | fixed | Locked the bucket\nF-6 | accepted | By design'}]}
stream = TestClient(Starlette(routes=[Route('/', endpoint, methods=['POST'])])).post('/', json=run).text
assert SEEN, 'the fake gateway was never called: ' + stream[:300]

def closed_empty(schema, path):
    """Paths of object schemas a model can only fill with {}."""
    found = []
    if isinstance(schema, dict):
        if schema.get('type') == 'object' and not schema.get('properties') and schema.get('additionalProperties') is False:
            found.append(path)
        for k, v in schema.items():
            found += closed_empty(v, f'{path}.{k}')
    elif isinstance(schema, list):
        for i, v in enumerate(schema):
            found += closed_empty(v, f'{path}[{i}]')
    return found

sent = {t['function']['name']: t['function'].get('parameters') for t in SEEN[0]['tools']}
for t in tools:
    assert t['name'] in sent, f"{t['name']} was not offered to the model"
    bad = [p for p in closed_empty(sent[t['name']], t['name']) if p != t['name']]
    assert not bad, f"the model can only send {{}} for {bad}: declare it as a string (JSON text) or list its fields"

args = ''.join(json.loads(l[5:]).get('delta', '') for l in stream.splitlines() if l.startswith('data:') and '"TOOL_CALL_ARGS"' in l)
assert json.loads(args) == CALL, args
got = node("import {actionArgs,findingUpdates} from './frontend/src/action-args.js';console.log(JSON.stringify(findingUpdates(actionArgs(" + args + "))))")
assert got == UPDATES, got

src = (R / 'frontend/src/copilot-tools.js').read_text()
assert "args:{type:'string'" in src, 'propose_page_action takes its arguments as JSON text'
assert "import {TOOLS} from './copilot-tools.js'" in (R / 'frontend/src/copilot.jsx').read_text()
print('Passed: every Copilot tool reaches the model with fields it can fill, and a proposed action arrives whole.')
