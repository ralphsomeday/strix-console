"""0.18.0: the browser tab shows the Strix Console icon (docs/icon.png) on every page."""
import pathlib, re
from PIL import Image
R = pathlib.Path(__file__).resolve().parents[1]
html = (R / 'frontend/index.html').read_text()
pub = R / 'frontend/public'

assert '<link rel="icon" href="/static/favicon.ico" sizes="48x48"/>' in html, 'classic favicon for every browser'
assert '<link rel="icon" type="image/png" sizes="192x192" href="/static/icon-192.png"/>' in html, 'sharp icon on high-density screens'
assert '<link rel="apple-touch-icon" href="/static/apple-touch-icon.png"/>' in html, 'home-screen icon on iPhone and iPad'

ico = Image.open(pub / 'favicon.ico')
assert ico.format == 'ICO' and {(16, 16), (32, 32), (48, 48)} <= set(ico.info.get('sizes', set())), ico.info
for name, size in (('icon-192.png', 192), ('apple-touch-icon.png', 180)):
    img = Image.open(pub / name)
    assert img.format == 'PNG' and img.size == (size, size), (name, img.size)
apple = Image.open(pub / 'apple-touch-icon.png').convert('RGBA')
assert apple.getpixel((0, 0))[3] == 255, 'iOS draws its own rounded corners: the touch icon is a full square, no transparency'

web = (R / 'app/web.py').read_text()
assert re.search(r'@app\.get\("/favicon\.ico", include_in_schema=False\)\s+def favicon\(\):\s+return FileResponse\(Path\(__file__\)\.parent / "static/favicon\.ico"', web), \
    'browsers and tools that ask for /favicon.ico at the root get the icon'
print('Passed: favicon.ico, 192px and Apple touch icons linked from every page and served at /favicon.ico.')
