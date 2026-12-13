"""Live check for parallel scans on one Worker: two isolated Strix sandboxes with their own Caido at once.
Run as root in the Worker shell: python -m app.parallel_probe. Contacts nothing but 127.0.0.1."""
import asyncio, json, os, shutil, subprocess, sys
from pathlib import Path
from .isolation import isolate

BASE = Path('/workspace/jobs')


async def one(name, uid, port):
    root = BASE / ('probe-' + name)
    shutil.rmtree(root, ignore_errors=True)
    (root / 'home').mkdir(parents=True, mode=0o700)
    for p in (root, root / 'home'):
        os.chown(p, uid, uid)
    keep = {'PATH', 'LANG', 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'REQUESTS_CA_BUNDLE', 'AGENT_BROWSER_EXECUTABLE_PATH',
            'AGENT_BROWSER_ARGS', 'RAILWAY_PROJECT_ID', 'STRIX_RUNTIME_BACKEND', 'STRIX_DISABLE_PROXY'}  # as the Worker passes
    env = {k: v for k, v in os.environ.items() if k in keep} | {'HOME': '/workspace/home', 'STRIX_CAIDO_PORT': str(port),
                                                               'PYTHONUNBUFFERED': '1'}
    cmd = isolate(['/opt/strix/bin/python', '/opt/railgenius/probe_child.py', name], root=root, uid=uid, gid=uid)
    proc = await asyncio.create_subprocess_exec(*cmd, env=env, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.STDOUT, start_new_session=True)
    out = (await asyncio.wait_for(proc.communicate(), 240))[0].decode(errors='replace')
    subprocess.run(['pkill', '-KILL', '-u', str(uid)])
    found = [json.loads(l[6:]) for l in out.splitlines() if l.startswith('PROBE ')]
    outside = sorted(os.listdir(root))
    shutil.rmtree(root, ignore_errors=True)
    if proc.returncode or not found:
        print(out[-3000:])
        return {'name': name, 'ok': False}
    return found[0] | {'ok': True, 'outside': outside}


async def main():
    assert os.getuid() == 0, 'run as root'
    BASE.mkdir(parents=True, exist_ok=True)
    a, b = await asyncio.gather(one('a', 64001, 48124), one('b', 64002, 48125))
    for r in (a, b):
        print(json.dumps(r))
    ok = (a['ok'] and b['ok'] and a['port'] != b['port'] and 'mine-a.txt' in a['listing'] and 'mine-b.txt' not in a['listing'] and 'tmp-a.txt' in a['tmp'] and 'tmp-b.txt' not in a['tmp'] and 'tmp-a.txt' not in b['tmp']
          and 'mine-b.txt' in b['listing'] and 'mine-a.txt' not in b['listing'] and a['uid'] == 64001 and b['uid'] == 64002
          and str(a['port']) in a['proxy'] and str(b['port']) in b['proxy'] and 'mine-a.txt' in a['outside'])
    print('PARALLEL_PROBE', 'PASSED' if ok else 'FAILED')
    sys.exit(0 if ok else 1)

asyncio.run(main())
