"""0.25.0: the exploration graph's nodes, lines and columns come from one pure module (graph-model.js), built from the
events record the Activity panel already loads. Columns run left to right: each node sits one column right of what
points to it, like ARTEX's exploration graph (our own code; ARTEX is AGPL)."""
import json, pathlib, subprocess
R = pathlib.Path(__file__).resolve().parents[1]

def run(js):
    src = "import * as G from './frontend/src/graph-model.js';" + js
    out = subprocess.run(['node', '--input-type=module', '-e', src], cwd=R, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)

data = {'targets': ['app.example.com'],
        'agents': [{'id': 'root', 'name': 'Root agent', 'status': 'completed', 'steps': 40, 'task': 'Map the app'},
                   {'id': 'a1', 'name': 'Auth agent', 'parent': 'root', 'status': 'completed', 'steps': 12},
                   {'id': 'a2', 'name': 'IDOR agent', 'parent': 'root', 'status': 'failed', 'steps': 7},
                   {'id': 'a3', 'name': 'Deep agent', 'parent': 'a1', 'status': 'completed', 'steps': 3},
                   {'id': 'orphan', 'name': 'Lost parent', 'parent': 'nobody', 'status': 'completed', 'steps': 1}],
        'events': [{'kind': 'note', 'agent': 'a1', 'title': 'Login uses JWT'}] +
                  [{'kind': 'note', 'agent': 'a2', 'title': f'Note {i}'} for i in range(11)] +
                  [{'kind': 'step', 'agent': 'a2', 'text': 'curl …'}],
        'findings': [{'id': 'f1', 'agent': 'a2', 'severity': 'high', 'title': 'IDOR on orders'},
                     {'id': 'f2', 'severity': 'low', 'title': 'No agent recorded'}]}
D = json.dumps(data)
g = run(f"console.log(JSON.stringify(G.buildGraph({D},{{goal:'Full assessment'}})))")
nodes = {n['id']: n for n in g['nodes']}
edges = {(e['source'], e['target']): e['rel'] for e in g['edges']}

# Kinds and their data
assert nodes['start']['kind'] == 'start' and nodes['start']['data']['title'] == 'Full assessment' and nodes['start']['data']['targets'] == ['app.example.com']
assert nodes['a:root']['kind'] == 'agent' and nodes['a:root']['data']['findings'] == 0 and nodes['a:a2']['data']['findings'] == 1
assert nodes['a:a2']['data']['status'] == 'failed' and nodes['a:root']['data']['task'] == 'Map the app'
assert nodes['f:f1']['kind'] == 'finding' and nodes['f:f1']['data']['severity'] == 'high' and nodes['f:f1']['data']['findingId'] == 'f1'
assert sum(1 for n in g['nodes'] if n['kind'] == 'note') == 5, 'a1: 1 note; a2: 4 of 11 notes'
assert nodes['more:a2']['kind'] == 'more' and nodes['more:a2']['data']['count'] == 7 and nodes['more:a2']['data']['agent'] == 'a2'
assert not any(n['kind'] == 'note' and n['data'].get('title') == 'curl …' for n in g['nodes']), 'steps are not notes'

# Lines
assert edges[('start', 'a:root')] == 'spawns' and edges[('a:root', 'a:a1')] == 'spawns' and edges[('a:a1', 'a:a3')] == 'spawns'
assert edges[('start', 'a:orphan')] == 'spawns', 'an agent whose parent is missing hangs off Start'
assert edges[('a:a2', 'f:f1')] == 'proves' and edges[('start', 'f:f2')] == 'proves', 'a finding with no agent hangs off Start'
assert edges[('a:a2', 'more:a2')] == 'learned' and sum(1 for (s, t), r in edges.items() if s == 'a:a2' and r == 'learned') == 5
assert len({e['id'] for e in g['edges']}) == len(g['edges']), 'edge ids are unique'

# Columns: one right of what points to it; positions follow columns and rows; no two nodes overlap
assert nodes['start']['col'] == 0 and nodes['a:root']['col'] == 1 and nodes['a:a1']['col'] == 2 and nodes['a:a3']['col'] == 3
assert nodes['f:f1']['col'] == 3 and nodes['f:f2']['col'] == 1 and nodes['a:orphan']['col'] == 1
for n in g['nodes']:
    assert n['x'] == n['col'] * run('console.log(G.COL_W)') and n['y'] == n['row'] * run('console.log(G.ROW_H)'), n
spots = [(n['col'], n['row']) for n in g['nodes']]
assert len(spots) == len(set(spots)), 'no two nodes share a spot'
# In a column, children follow the order of what they come from: a1's children sit above a2's
assert nodes['a:a3']['row'] < nodes['f:f1']['row']

# Chain: the agent, everything above it and everything under it
chain = set(run(f"const g=G.buildGraph({D},{{}});console.log(JSON.stringify(G.chainOf(g,'a:a1')))"))
assert {'a:a1', 'a:root', 'start', 'a:a3', 'n:a1:0'} <= chain and 'a:a2' not in chain and 'f:f1' not in chain, chain

# Empty and odd input never throws
e = run("console.log(JSON.stringify(G.buildGraph({},{})))")
assert [n['id'] for n in e['nodes']] == ['start'] and e['edges'] == []
e = run("console.log(JSON.stringify(G.buildGraph({agents:'x',events:null,findings:[null,{id:'z'}]},{})))")
assert {n['id'] for n in e['nodes']} == {'start', 'f:z'}
# Cycles in parent links (corrupt data) don't hang or lose agents
e = run("console.log(JSON.stringify(G.buildGraph({agents:[{id:'x',parent:'y'},{id:'y',parent:'x'}]},{})))")
assert {'a:x', 'a:y'} <= {n['id'] for n in e['nodes']}
# Size: 400 agents with notes build quickly
big = run("const agents=[{id:'r'}];for(let i=0;i<400;i++)agents.push({id:'a'+i,parent:i%5?'a'+(i-1):'r'});const events=agents.flatMap(a=>[1,2,3].map(k=>({kind:'note',agent:a.id,title:'n'+k})));const t=Date.now();const g=G.buildGraph({agents,events},{open:agents.map(a=>a.id)});console.log(JSON.stringify({n:g.nodes.length,ms:Date.now()-t}))")
assert big['n'] == 1 + 401 + 401 * 3 and big['ms'] < 500, big
print('Passed: graph model builds typed nodes, lines, columns and chains from the events record.')

# Review fixes (0.25.0)
# Duplicate ids (odd data) never give two nodes or lines the same id.
d = run("const g=G.buildGraph({agents:[{id:'a'},{id:'b'}],findings:[{id:'x',agent:'a'},{id:'x',agent:'b'}]},{});console.log(JSON.stringify({n:g.nodes.map(n=>n.id),e:g.edges.map(e=>e.id)}))")
assert len(d['n']) == len(set(d['n'])) and len(d['e']) == len(set(d['e'])), d
# A wide fan-out folds (over 30 agents, 12 children each), saying how many agents and findings are folded; open shows all.
wide = "const agents=[{id:'r'}];for(let i=0;i<35;i++)agents.push({id:'c'+i,parent:'r'});const findings=[{id:'z',agent:'c30'}];"
f = run(wide + "const g=G.buildGraph({agents,findings},{});console.log(JSON.stringify(g.nodes.filter(n=>n.kind==='moreagents'||n.kind==='agent').map(n=>[n.id,n.kind,n.data])))")
assert sum(1 for x in f if x[1] == 'agent') == 13, 'root + 12 children'
more = [x for x in f if x[1] == 'moreagents']
assert len(more) == 1 and more[0][2]['count'] == 23 and more[0][2]['findings'] == 1 and more[0][2]['parent'] == 'r', more
o = run(wide + "const g=G.buildGraph({agents,findings},{open:['r']});console.log(JSON.stringify(g.nodes.filter(n=>n.kind==='agent').length))")
assert o == 36
small = run("const agents=[{id:'r'}];for(let i=0;i<20;i++)agents.push({id:'c'+i,parent:'r'});console.log(JSON.stringify(G.buildGraph({agents},{}).nodes.some(n=>n.kind==='moreagents')))")
assert small is False, 'runs of 30 agents or fewer show everything'
print('Passed: duplicate ids and wide fan-outs handled.')
