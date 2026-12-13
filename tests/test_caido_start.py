"""The Railway sandbox must start Caido the way strix-sandbox's entrypoint does (guest login on),
and the Worker must reap every process a scan user leaves behind (setsid escapes the process group)."""
import sys,types,pathlib,asyncio,os
os.environ['STRIX_CAIDO_PORT']='48123'
R=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(R/'runtime'));sys.path.insert(0,str(R))
# railway_backend imports the Strix/agents SDK at module level; stub them for this unit test.
for name in ['agents','agents.sandbox','agents.sandbox.sandboxes','agents.sandbox.sandboxes.unix_local','strix','strix.runtime','strix.runtime.backends','strix.runtime.session_manager','strix.tools','strix.tools.proxy','strix.tools.proxy.caido_api']:
    sys.modules.setdefault(name,types.ModuleType(name))
sys.modules['agents.sandbox.sandboxes.unix_local'].UnixLocalSandboxClient=object
sys.modules['agents.sandbox.sandboxes.unix_local'].UnixLocalSandboxClientOptions=object
sys.modules['strix.runtime.backends'].register_backend=lambda *a:None
sys.modules['strix.runtime.session_manager']._CONTAINER_CAIDO_PORT=48080
sys.modules['strix.tools.proxy.caido_api']._DEFAULT_CAIDO_URL='http://127.0.0.1:48080'
import railway_backend as rb
# Several scans share one container: each Strix process gets its own Caido port (STRIX_CAIDO_PORT).
assert rb.caido_port()==48123
rb.register()
assert sys.modules['strix.runtime.session_manager']._CONTAINER_CAIDO_PORT==48123,'Strix must ask for the per-job port'
assert sys.modules['strix.tools.proxy.caido_api']._DEFAULT_CAIDO_URL=='http://127.0.0.1:48123'
assert rb.caido_wanted((48123,)) and not rb.caido_wanted((48080,)) and not rb.caido_wanted(())
for bad in ['80','70000','x']:
    os.environ['STRIX_CAIDO_PORT']=bad
    try:rb.caido_port();raise AssertionError(bad)
    except ValueError:pass
os.environ['STRIX_CAIDO_PORT']='48123'
# Each scan sees its own /workspace through a private mount namespace, then drops to its scan user.
from app.isolation import isolate
cmd=isolate(['/usr/local/bin/strix','-n'],root=pathlib.Path('/workspace/jobs/a b$c'),uid=61001,gid=61001)
assert cmd[:5]==['unshare','--mount','--propagation','private','--'],cmd
script=cmd[cmd.index('-c')+1]
assert 'mount --bind' in script and '/workspace' in script and 'setpriv' in script and '--reuid' in script and '--clear-groups' in script
for d in ('/tmp','/var/tmp','/dev/shm'):assert f'mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs {d} || exit 97' in script,('each scan gets a private',d)
assert script.index('tmpfs')<script.index('setpriv'),'mounted before dropping to the scan user'
assert 'a b$c' not in script and '/workspace/jobs/a b$c' in cmd,'the job folder is an argument, never part of the shell text'
assert cmd[-2:]==['/usr/local/bin/strix','-n'] and '61001' in cmd
s=rb.caido_start_script(48080)
for flag in ['--listen 127.0.0.1:48080','--allow-guests','--no-logging','--no-open','--import-ca-cert','setsid']:
    assert flag in s,flag
assert 'env -u http_proxy' in s and '-u https_proxy' in s and '-u ALL_PROXY' in s,'Caido must not inherit the proxy env pointing at itself'
assert '.pki/nssdb' in s and 'certutil -A' in s,'browser must trust the testing CA'
assert 'loginAsGuest' in s,'script must prove guest login works before Strix bootstraps'
class R_:
    def __init__(s,ok):s._ok=ok
    def ok(s):return s._ok
class S:
    def __init__(s,ok):s.calls=[];s._ok=ok
    async def exec(s,*a,timeout=None):s.calls.append(a);return R_(s._ok)
ok=S(True);asyncio.run(rb.start_caido(ok,48080));assert ok.calls[0][:2]==('bash','-c')
try: asyncio.run(rb.start_caido(S(False),48080));raise AssertionError('failure must raise')
except RuntimeError as e: assert 'Caido' in str(e)
from app.worker import reap_scanner
calls=[];reap_scanner(1234,run=lambda c,**k:calls.append(c))
assert ['pkill','-KILL','-u','1234'] in calls,calls
d=(R/'deploy/railway/worker.Dockerfile').read_text()
assert 'chmod 644 /app/certs/ca.p12' in d,'scan users must be able to read the testing CA bundle'
assert 'STRIX_DISABLE_PROXY=1' not in d,'Strix sets this itself inside the sandbox; a global 1 lies to tools while Caido is in use'
print('Passed: Caido starts with guest login, CA trust, no proxy loop; scan users are reaped.')
