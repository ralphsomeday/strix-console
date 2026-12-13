from pathlib import Path
import re,json
r=Path(__file__).resolve().parents[1]
v=(r/'VERSION').read_text().strip()
assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",v)
assert json.loads((r/'frontend/package.json').read_text())["version"]==v
print('UI release consistent:',v)
