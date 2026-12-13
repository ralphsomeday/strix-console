"""Static checks on .railway/railway.ts: the Railway project template must be deployable and ship no secrets."""
import pathlib,re,sys
R=pathlib.Path(__file__).resolve().parents[1]
src=(R/'.railway'/'railway.ts').read_text()
def block(name):
 m=re.search(r'const '+name+r' = service\("'+name+r'", \{(.*?)\n  \}\);',src,re.S);assert m,f'service {name} missing';return m.group(1)
def env(name):
 b=block(name);m=re.search(r'env: \{(.*?)\n    \},',b,re.S);assert m,f'{name} env missing'
 return dict(re.findall(r'^\s+([A-Z_0-9]+): (.+?),$',m.group(1),re.M))
services={n:block(n) for n in ['Bootstrap','Console','Worker','Keycloak']}
envs={n:env(n) for n in services}
problems=[]
assert 'postgres("Postgres")' in src,'managed Postgres missing'
assert 'postgres.Dockerfile' not in src,'custom Postgres image still referenced'
for n,b in services.items():
 path=re.search(r'dockerfilePath: "([^"]+)"',b).group(1)
 if not (R/path).is_file(): problems.append(f'{n}: {path} does not exist')
 if 'replicas: 1,' not in b: problems.append(f'{n}: must run exactly 1 replica')
 for k,v in envs[n].items():
  if re.search(r'PASSWORD|SECRET|TOKEN|_KEY$',k) and not (v.startswith('secret(') or v.startswith('"${{') or v.startswith('db.env.') or v=='operator("")'):
   problems.append(f'{n}.{k}: hard-coded secret {v}')
  for svc,var in re.findall(r'\$\{\{(\w+)\.(\w+)\}\}',v):
   if svc=='Postgres': continue
   if svc not in envs: problems.append(f'{n}.{k}: references unknown service {svc}')
   elif not var.startswith('RAILWAY_') and var not in envs[svc]: problems.append(f'{n}.{k}: {svc}.{var} is not defined')
 for banned in ['FIXTURE_EXECUTOR','LLM_API_KEY','STRIX_LLM']:
  if banned in envs[n]: problems.append(f'{n}: template must not set {banned}')
if 'start: "python -m deploy.railway.bootstrap_db"' not in services['Bootstrap']: problems.append('Bootstrap: must run deploy.railway.bootstrap_db')
for n in ['Console','Worker','Keycloak']:
 for k,v in envs[n].items():
  if 'db.env.' in v: problems.append(f'{n}.{k}: only Bootstrap may hold the Postgres superuser URL')
for k in ['ADMIN_DATABASE_URL','KEYCLOAK_DB_PASSWORD','WORKER_DB_PASSWORD']:
 if k in envs['Console']: problems.append(f'Console: internet-facing service must not hold {k}')
if 'domains' in services['Bootstrap'] or 'preDeploy' in services['Console']: problems.append('bootstrap must not run in the public Console')
for n in ['Console','Worker']:
 m=re.search(r'restartPolicyMaxRetries: (\d+)',services[n])
 if not m or int(m.group(1))<10: problems.append(f'{n}: needs >=10 restarts to outlast the first bootstrap')
for k in ['MAX_CONCURRENT_SCANS','MAX_TOTAL_RUNNING_BUDGET','MAX_QUEUED_SCANS']:
 if k not in envs['Console'] or not envs['Console'][k].startswith('operator('): problems.append(f'Console: {k} must be an operator setting')
 if envs['Worker'].get(k)!='"${{Console.'+k+'}}"': problems.append(f'Worker: {k} must reference Console.{k}')
for k in ['ASSESSMENTS_PAUSED','SCAN_ALLOWED_HOSTS','MAX_SCAN_MINUTES','MAX_AGENT_TURNS','MAX_CONCURRENT_SCANS','MAX_TOTAL_RUNNING_BUDGET','MAX_QUEUED_SCANS']:
 for n in ['Console','Worker']:
  if k in envs[n] and not (envs[n][k].startswith('operator(') or envs[n][k].startswith('"${{')): problems.append(f'{n}.{k}: operator setting must be preserved, not reset on apply')
if not envs['Console'].get('INBOUND_SECRET','').startswith('secret('): problems.append('Console: INBOUND_SECRET must be a generated secret')
for k in ['INBOUND_DOMAIN','INBOX_PROVIDER','TESTMAIL_API_KEY','TESTMAIL_NAMESPACE','MAILOSAUR_API_KEY','MAILOSAUR_SERVER']:
 if not envs['Console'].get(k,'').startswith('operator('): problems.append(f'Console: {k} must be an operator setting')
for k in ['TESTMAIL_API_KEY','MAILOSAUR_API_KEY']:
 if envs['Worker'].get(k)!='"${{Console.'+k+'}}"': problems.append(f'Worker: {k} must reference Console.{k}')
if 'Console.RAILWAY_PRIVATE_DOMAIN' not in envs['Worker'].get('CONSOLE_INTERNAL_URL',''): problems.append('Worker: CONSOLE_INTERNAL_URL must use the private network')
ign=re.search(r'ignore: \[(.*?)\]',src)
for k in ['GITHUB_*','LLM_API_KEY','STRIX_LLM']:
 if not ign or f'"{k}"' not in ign.group(1): problems.append(f'project: apply must leave {k} alone (variables.ignore)')
api=(R/'deploy/railway/api.Dockerfile').read_text()
if not re.search(r'COPY .*deploy/railway/bootstrap_db\.py|COPY deploy ',api): problems.append('api.Dockerfile does not copy bootstrap_db.py')
need={'Bootstrap':['ADMIN_DATABASE_URL','KEYCLOAK_DB_PASSWORD','CONSOLE_DB_PASSWORD','WORKER_DB_PASSWORD'],
      'Console':['APP_ENV','DATABASE_URL','OIDC_ISSUER','OIDC_CLIENT_ID','OIDC_CLIENT_SECRET','PUBLIC_BASE_URL','SESSION_SECRET','SETTINGS_ENCRYPTION_KEY','PERSONA_SECRET','WORKER_TOKEN','WORKER_URL'],
      'Worker':['APP_ENV','DATABASE_URL','WORKER_TOKEN','SCAN_ALLOWED_HOSTS','MAX_SCAN_MINUTES','MAX_AGENT_TURNS'],
      'Keycloak':['PORT','KC_DB_URL','KC_DB_USERNAME','KC_DB_PASSWORD','KC_HOSTNAME','KC_BOOTSTRAP_ADMIN_PASSWORD']}
for n,keys in need.items():
 for k in keys:
  if k not in envs[n]: problems.append(f'{n}: missing {k}')
for k in set(re.findall(r'\$\{(STRIX_[A-Z_]+)\}',(R/'deploy/railway/strix-realm.json').read_text())):
 if k not in envs['Keycloak']: problems.append(f'Keycloak: realm import needs {k}')
if 'healthcheck: "/health/ready"' in services['Keycloak']: problems.append('Keycloak: /health/ready is on management port 9000')
kc=(R/'deploy/railway/keycloak.Dockerfile').read_text()
if 'kc.sh build' not in kc or ' AS builder' not in kc or 'COPY --from=builder /opt/keycloak/' not in kc: problems.append('keycloak.Dockerfile: must pre-build Keycloak (kc.sh build) so start does not rebuild on every boot')
readme=(R/'README.md').read_text()
for k in ['MAX_AGENT_TURNS','MAX_CONCURRENT_SCANS','MAX_TOTAL_RUNNING_BUDGET','MAX_QUEUED_SCANS','PERSONA_SECRET','INBOUND_SECRET','INBOUND_DOMAIN','INBOX_PROVIDER','TESTMAIL_API_KEY','TESTMAIL_NAMESPACE','MAILOSAUR_API_KEY','MAILOSAUR_SERVER','CONSOLE_INTERNAL_URL']:
 if k not in envs['Console'] and k not in envs['Worker']: problems.append(f'template: {k} is not declared')
 if not re.search(r'^\| `'+k+'`',readme,re.M): problems.append(f'README: {k} needs a row in a variable table')
for phrase in ['dedicated test accounts','two per role','rotate','model provider sees']:
 if phrase not in readme: problems.append(f'README: persona guidance must mention "{phrase}"')
if problems: sys.exit('\n'.join(problems))
print('Railway config check passed: managed Postgres, 1 replica each, no hard-coded secrets, references resolve.')
