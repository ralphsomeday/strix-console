"""0.18.3: on a running assessment, the Budget and Steps lines sit at the same height. The Budget line holds the
Raise budget button and the Steps line does not, so both lines get the button's height and centre their text."""
import pathlib, re
R = pathlib.Path(__file__).resolve().parents[1]
css = (R / 'frontend/src/style.css').read_text()
m = re.search(r'\.live-meters \.budget-line\{([^}]*)\}', css)
assert m and 'min-height:32px' in m.group(1), 'both meter lines are as tall as the Raise budget button'
assert '.budget-line{display:flex;align-items:center' in css, 'text is centred on the line'
assert re.search(r'\.live-meters \.budget-raise\{[^}]*min-height:32px', css), 'the button sets that height, not its padding alone'
print('Passed: Budget and Steps lines line up on a running assessment.')
