"""0.17.1: Copilot answers are Markdown; the panel shows them formatted (tables, bold, code, lists, links) and builds
React elements from parsed data, never HTML, so a model answer can't inject markup or script links."""
import json, pathlib, subprocess

R = pathlib.Path(__file__).resolve().parents[1]
ANSWER = """On the Overview page I can see one persona per role. For a proper seller-vs-customer test you want **two per role**:

| Role | You have | You need |
|---|---|---|
| Customer | `shop-buyer` (Dev), `shop-buyer-prod` (Prod) | A second customer |
| Seller | `shop-seller` (Dev) | A second seller |

With that set, the agents can check both directions:
- **Horizontal**: customer A tries to read customer B's data.
- **Vertical**: customer tries seller-only actions
  and the other way round.
  - nested detail

Two quick things:
1. Which environment: **Development** or **Production**?
2. Do you already have test accounts?

> A quoted line

```
curl https://shop.example/api
```
See [the personas page](/app/personas), [docs](https://docs.example.com/x) and [bad](javascript:alert(1)). Half **open
"""


def parse(text):
    script = ("import {parseMarkdown} from './frontend/src/markdown.js';"
              "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>console.log(JSON.stringify(parseMarkdown(s))));")
    out = subprocess.run(['node', '--input-type=module', '-e', script], input=text, capture_output=True, text=True, cwd=R, check=True)
    return json.loads(out.stdout)


def flat(tokens):
    return ''.join(t.get('v', '') + flat(t.get('c', [])) for t in tokens)


blocks = parse(ANSWER)
kinds = [b['t'] for b in blocks]
assert kinds == ['p', 'table', 'p', 'ul', 'p', 'ol', 'quote', 'pre', 'p'], kinds
assert any(t['t'] == 'b' and flat(t['c']) == 'two per role' for t in blocks[0]['c'])
table = blocks[1]
assert [flat(c) for c in table['head']] == ['Role', 'You have', 'You need'] and len(table['rows']) == 2
assert [t['t'] for t in table['rows'][0][1] if t['t'] != 'text'] == ['code', 'code'] and table['rows'][0][1][0]['v'] == 'shop-buyer'
ul = blocks[3]
assert len(ul['items']) == 2 and ul['items'][0]['c'][0]['t'] == 'b', ul
assert 'and the other way round' in flat(ul['items'][1]['c']) and ul['items'][1]['sub'][0]['t'] == 'ul', 'continuation lines and nested lists stay in their item'
ol = blocks[5]
assert len(ol['items']) == 2 and ol['start'] == 1
assert blocks[7]['v'] == 'curl https://shop.example/api'
links = [t for t in blocks[8]['c'] if t['t'] == 'a']
assert [l['href'] for l in links] == ['/app/personas', 'https://docs.example.com/x'], 'only http(s) and in-app links become links'
assert 'javascript' not in json.dumps(blocks[8]) and 'bad' in flat(blocks[8]['c'])
assert '**open' in flat(blocks[8]['c']), 'an unclosed marker while the answer streams stays plain text'
assert parse('') == [] and parse('| a | b |')[0]['t'] == 'p', 'a table row without its separator yet is still text'

view = (R / 'frontend/src/markdown-view.jsx').read_text()
copilot = (R / 'frontend/src/copilot.jsx').read_text()
css = (R / 'frontend/src/style.css').read_text()
assert 'dangerouslySetInnerHTML' not in view + copilot
assert "import Markdown from './markdown-view.jsx'" in copilot and '<Markdown text={m.content}/>' in copilot
assert 'rel="noopener noreferrer"' in view and '<Link to={' in view
assert '.md ul{list-style:disc' in css and '.md ol{list-style:decimal' in css, 'the base reset removes list markers; answers need them back'
assert '.md-table{' in css and 'overflow-x:auto' in css.split('.md-table{', 1)[1].split('}', 1)[0], 'a wide table scrolls inside the narrow drawer'
print('Passed: Copilot answers render as formatted text: tables, bold, code, lists and safe links, never raw HTML.')
