"""One half of app/parallel_probe.py: runs as a scan user inside its own mount namespace."""
import asyncio, json, os, sys
sys.path.insert(0, '/opt/railgenius')
from railway_backend import register, caido_port


async def main(name):
    register()
    from strix.runtime import session_manager as sm
    scan = 'rg-parallel-' + name
    try:
        bundle = await sm.create_or_reuse(scan_id=scan, image='not-used-on-railway', local_sources=[], proxy=True)
        await asyncio.wait_for(bundle['caido_client'].get(), 120)  # raises unless guest login + project worked
        r = await bundle['session'].exec('sh', '-c', f'printf {name} > /workspace/mine-{name}.txt; printf {name} > /tmp/tmp-{name}.txt; sleep 4; '
                                         'ls -A /workspace | tr "\\n" " "; echo; ls -A /tmp | tr "\\n" " "; echo; echo "$http_proxy"', timeout=30)
        listing, tmp, proxy = r.stdout.decode().strip().split('\n')[-3:]
        print('PROBE ' + json.dumps({'name': name, 'uid': os.getuid(), 'port': caido_port(), 'caido': True,
                                     'listing': listing.split(), 'tmp': tmp.split(), 'proxy': proxy}), flush=True)
    finally:
        await sm.cleanup(scan)

asyncio.run(main(sys.argv[1]))
