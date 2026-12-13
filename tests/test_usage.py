"""Cost, tokens and model are stored per assessment and shown in the list and details. Fixture only."""
import os,sys,time,json,pathlib,tempfile,asyncio
from unittest.mock import patch
import httpx
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R))
from app.usage import usage_from_run_record,usage_from_log

u=usage_from_run_record({'llm_usage':{'input_tokens':13900000,'output_tokens':117300,'total_tokens':14017300,'input_tokens_details':{'cached_tokens':13600000},'cost':2.8508}})
assert u=={'cost_usd':2.8508,'input_tokens':13900000,'cached_tokens':13600000,'output_tokens':117300,'usage_source':'run_record'},u
assert usage_from_run_record({})is None and usage_from_run_record({'llm_usage':'x'}) is None
banner='│  Input Tokens 13.9M  ·  Cached Tokens 13.6M  ·  Output Tokens 117.3K  ·  │\n│  Cost $2.8508   │'
assert usage_from_log(banner)=={'cost_usd':2.8508,'input_tokens':13900000,'cached_tokens':13600000,'output_tokens':117300,'usage_source':'log'},usage_from_log(banner)
assert usage_from_log('Input Tokens 812 · Output Tokens 1.2K · Cost $0.0100')['cached_tokens']==0
assert usage_from_log('no stats here') is None
both='Input Tokens 13.8M · Cached Tokens 13.5M · Output Tokens 115.7K · Cost $2.8300\n...\n'+banner
assert usage_from_log(both)['cost_usd']==2.8508 and usage_from_log(both)['input_tokens']==13900000,'the final summary wins over a mid-scan one'

from tests.pg import temporary_database
from tests.test_artifacts import H,env,body,wait
async def main():
    with tempfile.TemporaryDirectory() as td, temporary_database() as dsn, patch.dict(os.environ,env(td,dsn),clear=True):
        from app.worker import create_app
        app=create_app()
        async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
            j=(await c.post('/jobs',json=body('http://localhost/'),headers=H)).json()['id']
            d=await wait(c,j,{'completed'})
            assert d['usage']=={'cost_usd':0.0123,'input_tokens':4000,'cached_tokens':1000,'output_tokens':500,'source':'run_record'},d.get('usage')
            listed=[x for x in (await c.get('/jobs',headers=H)).json() if x['id']==j][0]
            assert listed['usage']['cost_usd']==0.0123 and 'configured_model' in listed
        # an older finished job with only its stored log gets backfilled at start-up
        import psycopg
        with psycopg.connect(dsn,autocommit=True) as pg:
            pg.execute("INSERT INTO jobs (id,owner,scan,status,created,ended,scanner_uid) VALUES (%s,'one',%s,'completed',%s,%s,999)",('a'*32,json.dumps(body('http://localhost/')),time.time(),time.time()))
            pg.execute("INSERT INTO job_artifacts VALUES (%s,'log_tail',%s,%s)",('a'*32,'Input Tokens 2.0M · Cached Tokens 1.5M · Output Tokens 40.0K · Cost $0.9000'.encode(),time.time()))
        app=create_app()
        async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://worker') as c:
            d=(await c.get('/jobs/'+'a'*32,headers=H)).json()
            assert d['usage']=={'cost_usd':0.9,'input_tokens':2000000,'cached_tokens':1500000,'output_tokens':40000,'source':'log'},d['usage']
asyncio.run(main())
src=(R/'frontend/src/main.jsx').read_text()
assert 'function UsageLine' in src and src.count('<UsageLine')>=2,'usage shown in list and details'
print('Passed: usage parsed, stored per job, backfilled from logs, exposed in list and details.')
