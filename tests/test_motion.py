"""Stage 1 motion: static checks (the browser check is manual, see the plan)."""
import pathlib,re
R=pathlib.Path(__file__).resolve().parents[1]
src=(R/'frontend/src/main.jsx').read_text();css=(R/'frontend/src/style.css').read_text()
assert 'function Skeleton' in src and src.count('<Skeleton')>=3,'skeletons in list, queue and details'
assert "key={loc.pathname+'|'+wsId} className=\"page-enter\"" in src,'route transition (and a fresh page when the workspace changes)'
assert '@media (prefers-reduced-motion: reduce)' in css
for cls in ('.page-enter','.skeleton','.row-enter','.pressable'):assert cls in css,cls
decls=[d for d in re.findall(r'(?:animation|transition):([^;}]*)',css) if 'infinite' not in d]  # loading shimmer loops are not UI motion
durations=[int(x) for d in decls for x in re.findall(r'(\d+)ms',d)]
assert durations and max(durations)<=250,'motion stays within 120-250 ms'
assert not re.search(r'transition:[^;}]*\b(width|height|top|left)\b',css),'transform/opacity only'
assert 'className={cls+\' pressable\'}' in src or "cls='button pressable '" in src,'buttons press in'
import re as _re
rm=css[css.index('@media (prefers-reduced-motion: reduce)'):]
assert 'animation:fade-in' in rm and 'translate' not in rm.split('}}')[0],'reduced motion keeps an opacity-only crossfade'
assert '@keyframes fade-in{from{opacity:0}to{opacity:1}}' in css
assert 'key={tab} className="page-enter"' in src,'settings tabs animate when switched'
assert '.settings-feedback{min-height:77px' not in css,'no empty slot between tabs and content'
print('Passed: motion classes, skeletons, route transition and reduced motion present.')
