"""Bootstrap creates per-service roles and databases on Railway's managed Postgres, and is safe to re-run."""
import os,sys,pathlib,subprocess,secrets
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
import psycopg
from psycopg.conninfo import conninfo_to_dict,make_conninfo
ADMIN=os.environ['TEST_DATABASE_URL']
PAIRS=['keycloak','strix_web','strix_worker']
def cleanup():
 with psycopg.connect(ADMIN,autocommit=True) as c:
  for n in PAIRS:
   c.execute(f'DROP DATABASE IF EXISTS {n} WITH (FORCE)');c.execute(f'DROP ROLE IF EXISTS {n}')
def run(pw):
 env={'PATH':os.environ['PATH'],'ADMIN_DATABASE_URL':ADMIN,'KEYCLOAK_DB_PASSWORD':pw['k'],'CONSOLE_DB_PASSWORD':pw['c'],'WORKER_DB_PASSWORD':pw['w']}
 return subprocess.run([sys.executable,'-m','deploy.railway.bootstrap_db'],cwd=R,env=env,capture_output=True,text=True)
def test_bootstrap_idempotent():
 cleanup()
 try:
  pw={k:secrets.token_urlsafe(24)+"'\"" for k in 'kcw'}
  first=run(pw);assert first.returncode==0,first.stderr
  for n in PAIRS:assert f'role {n}' in first.stdout and f'database {n}' in first.stdout,first.stdout
  second=run(pw);assert second.returncode==0,second.stderr
  assert 'created: none' in second.stdout,second.stdout
  with psycopg.connect(make_conninfo(**(conninfo_to_dict(ADMIN)|{'user':'strix_worker','password':pw['w'],'dbname':'strix_worker'}))) as c:
   c.execute('CREATE TABLE owned_check (x int)')
  rotated=dict(pw,w=secrets.token_urlsafe(24));assert run(rotated).returncode==0
  with psycopg.connect(make_conninfo(**(conninfo_to_dict(ADMIN)|{'user':'strix_worker','password':rotated['w'],'dbname':'strix_worker'}))) as c:
   c.execute('SELECT 1')
 finally:
  cleanup()
def test_missing_password():
 r=subprocess.run([sys.executable,'-m','deploy.railway.bootstrap_db'],cwd=R,env={'PATH':os.environ['PATH'],'ADMIN_DATABASE_URL':ADMIN},capture_output=True,text=True)
 assert r.returncode!=0 and 'KEYCLOAK_DB_PASSWORD' in r.stderr,(r.returncode,r.stderr)
test_bootstrap_idempotent();test_missing_password()
print('Passed: bootstrap creates owned roles/databases, re-runs as a no-op, rotates passwords, rejects missing secrets.')
