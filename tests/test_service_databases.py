"""Regression (0.14.0): in a deployment the Console and the Worker each have their own database (strix_web, strix_worker).
Findings and the Overview read the Worker's job_artifacts and jobs tables from the Console and failed with
'relation "job_artifacts" does not exist'. Console code may only reach Worker data through the Worker's API."""
import pathlib,re,sys
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from app.migrations import WORKER_MIGRATIONS,WEB_MIGRATIONS
tables=lambda ms:set(re.findall(r'CREATE TABLE IF NOT EXISTS (\w+)',' '.join(ms)))
worker_only=tables(WORKER_MIGRATIONS)-tables(WEB_MIGRATIONS)
assert {'jobs','job_artifacts','job_archives'}<=worker_only,worker_only
console=[p for p in (R/'app').glob('*.py') if p.name not in {'worker.py','jobqueue.py','migrations.py','progress.py','agent_map.py','parallel_probe.py','strix_cmd.py','isolation.py','usage.py','report_pdf.py','redact.py'}]
bad=[]
for p in console:
    for n,line in enumerate(p.read_text().splitlines(),1):
        for t in worker_only:
            if re.search(r"\b(FROM|JOIN|INTO|UPDATE|to_regclass\(')\s*"+t+r"\b",line,re.I):bad.append(f'{p.name}:{n}: {t}')
assert not bad,'Console code reads Worker tables:\n'+'\n'.join(bad)
print('Passed: Console code reaches Worker data only through the Worker API.')
