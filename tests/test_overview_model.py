"""0.26.0: the Overview's charts come from one pure module (overview-model.js): the open-findings trend stacked by
severity, the change against 30 days ago, each environment's per-test line and the spend bars."""
import json, pathlib, subprocess
R = pathlib.Path(__file__).resolve().parents[1]

def run(js):
    out = subprocess.run(['node', '--input-type=module', '-e', "import * as M from './frontend/src/overview-model.js';" + js],
                         cwd=R, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)

z = dict(critical=0, high=0, medium=0, low=0, info=0)
trend = [dict(z, at=1000 + i * 86400, high=10 - i % 5, critical=1 if i < 3 else 0) for i in range(40)]
T = json.dumps(trend)

# Range: the last N days, never more than there is
assert len(run(f"console.log(JSON.stringify(M.rangePoints({T},30)))")) == 31
assert len(run(f"console.log(JSON.stringify(M.rangePoints({T},365)))")) == 40
assert run("console.log(JSON.stringify(M.rangePoints(null,30)))") == []

# Stacked areas: one closed path per level with findings, critical at the bottom; heights fit the box
s = run(f"console.log(JSON.stringify(M.stack(M.rangePoints({T},365),600,160)))")
assert s['max'] == 11 and [l['level'] for l in s['layers']] == ['critical', 'high'], s['layers']
for l in s['layers']:
    nums = [float(x) for x in l['d'].replace('M', ' ').replace('L', ' ').replace('Z', ' ').replace(',', ' ').split()]
    assert all(0 <= v <= 600 for v in nums[0::2]) and all(0 <= v <= 160 for v in nums[1::2]), l['d']
    assert l['d'].startswith('M') and l['d'].endswith('Z')
one = run(f"console.log(JSON.stringify(M.stack([{json.dumps(dict(z, at=1, low=2))}],600,160)))")
assert [l['level'] for l in one['layers']] == ['low'] and 'NaN' not in json.dumps(one), 'one point still draws, never NaN'
empty = run("console.log(JSON.stringify(M.stack([],600,160)))")
assert empty == {'max': 0, 'layers': []}
zero = run(f"console.log(JSON.stringify(M.stack([{json.dumps(dict(z, at=1))},{json.dumps(dict(z, at=2))}],600,160)))")
assert zero['layers'] == [] and 'NaN' not in json.dumps(zero)

# Change against 30 days ago: down is safer
c = run("console.log(JSON.stringify(M.change({high:2,low:1},{high:4,low:2,critical:1})))")
assert c == {'now': 3, 'before': 7, 'delta': -4, 'dir': 'down'}, c
assert run("console.log(JSON.stringify(M.change({high:2},{high:2})))")['dir'] == 'same'
assert run("console.log(JSON.stringify(M.change({high:3},null)))") == {'now': 3, 'before': None, 'delta': None, 'dir': 'same'}

# Per-test line: totals left to right, top is the biggest; a single test is a dot in the middle
t = run("console.log(JSON.stringify(M.testLine([{total:12},{total:9},{total:6}],120,28)))")
assert t['values'] == [12, 9, 6] and t['points'][0] == [2, 2] and t['points'][-1][0] == 118 and t['points'][-1][1] > t['points'][0][1], t
assert run("console.log(JSON.stringify(M.testLine([{total:0}],120,28)))")['points'] == [[60, 26]]
assert run("console.log(JSON.stringify(M.testLine([],120,28)))") == {'values': [], 'points': []}

# Spend bars: oldest on the left, today on the right, the most expensive day is full height
b = run("console.log(JSON.stringify(M.spendBars([{day:0,cost_usd:2,runs:1},{day:29,cost_usd:1,runs:2},{day:45,cost_usd:9,runs:1}],30,300,60)))")
assert len(b) == 2 and b[0]['day'] == 29 and b[0]['x'] < b[1]['x'] and b[1]['day'] == 0 and b[1]['height'] == 60 and b[0]['height'] == 30, b
assert all(0 <= x['x'] and x['x'] + x['width'] <= 300 for x in b)
assert run("console.log(JSON.stringify(M.spendBars([{day:0,cost_usd:0,runs:1}],30,300,60)))")[0]['height'] >= 1, 'a free run still shows'

# Pointer to point: the nearest point index, clamped
assert run("console.log(JSON.stringify([M.nearest(31,0,600),M.nearest(31,600,600),M.nearest(31,301,600),M.nearest(31,-5,600),M.nearest(1,200,600)]))") == [0, 30, 15, 0, 0]
print('Passed: the Overview charts (trend, change, per-test lines, spend bars) come from one pure module.')
