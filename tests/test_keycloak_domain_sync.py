"""Keycloak keeps the strix-console client's callback in step with the Console's public address.

The realm import sets the callback only once, at first start, so adding a custom domain to the
Console later broke sign-in: Keycloak kept accepting only the old *.up.railway.app callback.
Since 0.17.4 every Keycloak start points the client at STRIX_PUBLIC_BASE_URL through kcadm.
"""
import os,pathlib,subprocess,tempfile
R=pathlib.Path(__file__).resolve().parents[1];S=R/'deploy/railway/keycloak-start.sh'

def fake_kcadm(d,login_ok=True):
 log=d/'kcadm.log';p=d/'kcadm'
 p.write_text(f'''#!/bin/sh
printf '%s\\n' "$*" >> "{log}"
case "$1" in
 config) {'exit 0' if login_ok else 'exit 1'} ;;
 get) echo 0f1e2d3c-client-id ;;
esac
''');p.chmod(0o755);return p,log

def run(d,base,login_ok=True,extra=None):
 kcadm,log=fake_kcadm(d,login_ok)
 env={'PATH':os.environ['PATH'],'KC_SH':'/bin/echo','KC_WAIT_SECONDS':'0','KCADM':str(kcadm),'KC_SYNC_TRIES':'2','KC_SYNC_DELAY':'0',
      'STRIX_PUBLIC_BASE_URL':base,'KC_HOSTNAME':'https://kc.example.com','KC_BOOTSTRAP_ADMIN_USERNAME':'admin','KC_BOOTSTRAP_ADMIN_PASSWORD':'pw-test',**(extra or {})}
 r=subprocess.run(['sh',str(S)],env=env,capture_output=True,text=True,timeout=30)
 return r,(log.read_text().splitlines() if log.exists() else [])

with tempfile.TemporaryDirectory() as t:
 d=pathlib.Path(t)
 r,calls=run(d,'https://strix.example.com/')
 assert r.returncode==0 and r.stdout.strip()=='start --optimized --import-realm',(r.returncode,r.stdout,r.stderr)
 assert calls[0].startswith('config credentials ') and '--server http://localhost:8080' in calls[0] and '--realm master' in calls[0] and '--user admin' in calls[0],calls
 assert any(c.startswith('get clients ') and '-r strix' in c and 'clientId=strix-console' in c for c in calls),calls
 upd=[c for c in calls if c.startswith('update clients/0f1e2d3c-client-id ')]
 assert upd and '-r strix' in upd[0],calls
 assert 'redirectUris=["https://strix.example.com/auth/callback"]' in upd[0] and 'webOrigins=["https://strix.example.com"]' in upd[0],upd
 assert 'https://strix.example.com' in r.stderr,r.stderr

with tempfile.TemporaryDirectory() as t:
 d=pathlib.Path(t)
 r,calls=run(d,'https://strix.example.com',login_ok=False)
 assert r.returncode==0 and r.stdout.strip()=='start --optimized --import-realm',(r.returncode,r.stdout,r.stderr)
 assert not any(c.startswith('update') for c in calls),calls
 assert 'could not sign in' in r.stderr.lower() and 'KC_BOOTSTRAP_ADMIN_PASSWORD' in r.stderr and 'pw-test' not in r.stderr,r.stderr

with tempfile.TemporaryDirectory() as t:
 d=pathlib.Path(t)
 r,calls=run(d,'https://strix.example.com/"],"x')
 assert r.returncode!=0 and calls==[] and 'STRIX_PUBLIC_BASE_URL' in r.stderr,(r.returncode,calls,r.stderr)

# 0.18.4: every start also sets the strix realm's idle timeout to SESSION_IDLE_MINUTES (default 60, kept to 15-120),
# so an existing Keycloak follows the Console's setting (the realm import only applies on a first start).
for extra,seconds in (({},3600),({'SESSION_IDLE_MINUTES':'30'},1800),({'SESSION_IDLE_MINUTES':'999'},7200),({'SESSION_IDLE_MINUTES':'x; rm -rf /'},3600)):
 with tempfile.TemporaryDirectory() as t:
  r,calls=run(pathlib.Path(t),'https://strix.example.com',extra=extra)
  realm=[c for c in calls if c.startswith('update realms/strix ')]
  assert realm and f'ssoSessionIdleTimeout={seconds}' in realm[0],(extra,calls)

print('Passed: Keycloak points the Console client at the current public address and follows the Console idle timeout on every start.')
