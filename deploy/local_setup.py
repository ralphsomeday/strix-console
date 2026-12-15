import json,secrets,pathlib,os
R=pathlib.Path(__file__).resolve().parents[1];P=R/'.private';P.mkdir(mode=0o700,exist_ok=True);P.chmod(0o700);I=P/'import';I.mkdir(mode=0o755,exist_ok=True)
if (P/'secrets.json').exists():s=json.loads((P/'secrets.json').read_text())
else:
 s={k:secrets.token_urlsafe(36) for k in ['session','worker','client','postgres','webdb','workerdb','keycloakdb','admin_password','operator_password','outsider_password']};s['totp_secret']=secrets.token_hex(10).upper();(P/'secrets.json').write_text(json.dumps(s));(P/'secrets.json').chmod(0o600)
# Test-only account credentials. Production bootstrap must use generated temporary
# passwords and first-login password/OTP enrollment; do not ship this realm export.
import base64
s['totp_base32']=base64.b32encode(bytes.fromhex(s['totp_secret'])).decode().rstrip('=')
realm={'realm':'strix','enabled':True,'registrationAllowed':False,'resetPasswordAllowed':False,'rememberMe':False,'bruteForceProtected':True,'failureFactor':5,'sslRequired':'external','accessTokenLifespan':300,'ssoSessionIdleTimeout':3600,'groups':[{'name':'strix-operators'}],
'clients':[{'clientId':'strix-console','enabled':True,'publicClient':False,'secret':s['client'],'standardFlowEnabled':True,'directAccessGrantsEnabled':False,'implicitFlowEnabled':False,'redirectUris':['http://localhost:8787/auth/callback'],'webOrigins':['http://localhost:8787'],'attributes':{'pkce.code.challenge.method':'S256'},'protocolMappers':[{'name':'groups','protocol':'openid-connect','protocolMapper':'oidc-group-membership-mapper','config':{'claim.name':'groups','full.path':'true','id.token.claim':'true','access.token.claim':'true','userinfo.token.claim':'true'}}]}],
'users':[{'username':'operator','enabled':True,'emailVerified':True,'email':'operator@example.invalid','firstName':'Test','lastName':'Operator','groups':['/strix-operators'],'credentials':[{'type':'password','value':s['operator_password'],'temporary':False},{'type':'otp','secretData':json.dumps({'value':s['totp_base32']}),'credentialData':json.dumps({'subType':'totp','digits':6,'counter':0,'period':30,'algorithm':'HmacSHA1'})}]},{'username':'outsider','enabled':True,'emailVerified':True,'credentials':[{'type':'password','value':s['outsider_password'],'temporary':False}]}]}
(I/'strix-realm.json').write_text(json.dumps(realm));(I/'strix-realm.json').chmod(0o644)
sql='\n'.join(f"CREATE USER {n} WITH PASSWORD '{s[k]}';\nCREATE DATABASE {n} OWNER {n};" for n,k in [('keycloak','keycloakdb'),('strix_web','webdb'),('strix_worker','workerdb')]);(P/'init.sql').write_text(sql);(P/'init.sql').chmod(0o644)
k=json.loads((R/'keycloak-image.json').read_text())['digest'];pg=json.loads((R/'postgres-image.json').read_text())['digest']
compose=f'''services:
  postgres:
    image: postgres:17@{pg}
    environment:
      POSTGRES_PASSWORD: ${{POSTGRES_PASSWORD}}
    ports: ["127.0.0.1:8790:5432"]
    volumes:
      - pgdata:/var/lib/postgresql/data
      - ./.private/init.sql:/docker-entrypoint-initdb.d/init.sql:ro
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres"]
      interval: 2s
      retries: 30
  keycloak:
    image: quay.io/keycloak/keycloak:26.8.2@{k}
    command: ["start-dev", "--import-realm", "--hostname=http://localhost:8789"]
    environment:
      KC_DB: postgres
      KC_DB_URL: jdbc:postgresql://postgres:5432/keycloak
      KC_DB_USERNAME: keycloak
      KC_DB_PASSWORD: ${{KEYCLOAK_DB_PASSWORD}}
      KC_BOOTSTRAP_ADMIN_USERNAME: bootstrap-admin
      KC_BOOTSTRAP_ADMIN_PASSWORD: ${{KEYCLOAK_ADMIN_PASSWORD}}
      KC_HEALTH_ENABLED: "true"
    ports: ["127.0.0.1:8789:8080"]
    volumes: ["./.private/import:/opt/keycloak/data/import:ro"]
    depends_on:
      postgres:
        condition: service_healthy
volumes:
  pgdata:
'''
(R/'compose.local.yaml').write_text(compose);(P/'local.env').write_text(f"POSTGRES_PASSWORD={s['postgres']}\nKEYCLOAK_DB_PASSWORD={s['keycloakdb']}\nKEYCLOAK_ADMIN_PASSWORD={s['admin_password']}\n");(P/'local.env').chmod(0o600)
web={'APP_ENV':'local','PUBLIC_BASE_URL':'http://localhost:8787','OIDC_ISSUER':'http://localhost:8789/realms/strix','OIDC_CLIENT_ID':'strix-console','OIDC_CLIENT_SECRET':s['client'],'SESSION_SECRET':s['session'],'WORKER_TOKEN':s['worker'],'WORKER_URL':'http://127.0.0.1:8788','WEB_DATA_DIR':str(P/'web'),'DATABASE_URL':f"postgresql://strix_web:{s['webdb']}@127.0.0.1:8790/strix_web",'SCAN_ALLOWED_HOSTS':'127.0.0.1,localhost','MAX_SCAN_BUDGET_USD':'1'}
worker={'APP_ENV':'test','FIXTURE_EXECUTOR':'1','WORKER_TOKEN':s['worker'],'WORKER_DATA_DIR':str(P/'worker'),'DATABASE_URL':f"postgresql://strix_worker:{s['workerdb']}@127.0.0.1:8790/strix_worker",'SCAN_ALLOWED_HOSTS':'127.0.0.1,localhost','MAX_SCAN_BUDGET_USD':'1'}
for n,v in [('web-env.json',web),('worker-env.json',worker)]: (P/n).write_text(json.dumps(v));(P/n).chmod(0o600)
print('Prepared isolated local Keycloak/PostgreSQL test environment; generated credentials saved privately.')
