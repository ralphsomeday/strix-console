import os,sys,pathlib
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
import psycopg
from tests.pg import temporary_database
with temporary_database() as dsn:
 with psycopg.connect(dsn) as c:
  name=c.execute('select current_database()').fetchone()[0];assert c.execute('select 1').fetchone()[0]==1
 assert name.startswith('strix_test_'),name
with psycopg.connect(os.environ['TEST_DATABASE_URL']) as c:
 assert c.execute('select count(*) from pg_database where datname=%s',(name,)).fetchone()[0]==0
print('Passed: throwaway database created, used and dropped.')
