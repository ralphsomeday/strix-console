"""Reports left on the old Worker volume can be imported into job_artifacts, once, without duplicates."""
import os,sys,pathlib,subprocess,tempfile
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
import psycopg
from tests.pg import temporary_database
A,B,C='a'*32,'b'*32,'c'*32
def run(dsn,runs):
 r=subprocess.run([sys.executable,'-m','deploy.railway.import_reports',runs],cwd=R,env={'PATH':os.environ['PATH'],'DATABASE_URL':dsn},capture_output=True,text=True)
 assert r.returncode==0,r.stderr;return r.stdout.strip().splitlines()[-1]
with tempfile.TemporaryDirectory() as td, temporary_database() as dsn:
 os.environ['DATABASE_URL']=dsn
 from app.common import database
 from app.migrations import WORKER_MIGRATIONS,apply
 with database() as c:
  apply(c,'worker',WORKER_MIGRATIONS)
  for i,j in enumerate((A,B)): c.execute("INSERT INTO jobs (id,owner,scan,status,created,scanner_uid) VALUES (?,?,?,?,?,?)",(j,'op','{}','completed',1,20000+i))
 runs=pathlib.Path(td)
 for j in (A,B,C):(runs/j).mkdir();(runs/j/'report.md').write_text(f'# report {j[0]}')
 (runs/'not-a-job').mkdir();(runs/'not-a-job'/'report.md').write_text('ignored')
 assert run(dsn,td)=='imported=2 skipped=0 missing_job=1',run
 assert run(dsn,td)=='imported=0 skipped=2 missing_job=1'
 with psycopg.connect(dsn) as c:
  rows=dict(c.execute("SELECT job_id, convert_from(content,'UTF8') FROM job_artifacts WHERE kind='report'").fetchall())
 assert rows=={A:'# report a',B:'# report b'},rows
print('Passed: report import is idempotent and skips reports without a job.')
