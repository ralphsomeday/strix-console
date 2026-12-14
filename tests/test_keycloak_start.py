"""Keycloak must not import the realm before both public domains exist: --import-realm never overwrites a realm."""
import os,pathlib,subprocess
R=pathlib.Path(__file__).resolve().parents[1];S=R/'deploy/railway/keycloak-start.sh'
def run(base,host):
 env={'PATH':os.environ['PATH'],'KC_SH':'/bin/echo','KC_WAIT_SECONDS':'0','KCADM':'false','KC_SYNC_TRIES':'1','STRIX_PUBLIC_BASE_URL':base,'KC_HOSTNAME':host}
 return subprocess.run(['sh',str(S)],env=env,capture_output=True,text=True)
for base,host in [('https://','https://kc.up.railway.app'),('https://console.up.railway.app','https://'),('','https://kc.up.railway.app')]:
 r=run(base,host);assert r.returncode!=0 and 'public domain' in r.stderr,(base,host,r.returncode,r.stdout,r.stderr)
r=run('https://console.up.railway.app','https://kc.up.railway.app')
assert r.returncode==0 and r.stdout.strip()=='start --optimized --import-realm',(r.returncode,r.stdout,r.stderr)
print('Passed: Keycloak waits for both public domains before importing the realm.')
