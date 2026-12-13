"""Railway container runtime for Strix, not a hostile-tenant security boundary.
Several scans may share one Worker container: the Worker gives each Strix process its own /workspace
through a private mount namespace (app/isolation.py) and its own Caido port through STRIX_CAIDO_PORT."""
import os
import types
from pathlib import Path
from agents.sandbox.sandboxes.unix_local import UnixLocalSandboxClient, UnixLocalSandboxClientOptions
from strix.runtime.backends import register_backend

async def railway_local(*,image,manifest,exposed_ports,bind_mounts=None):
    if bind_mounts:
        raise ValueError('Host mounts are unsupported on Railway')
    if not os.environ.get('RAILWAY_PROJECT_ID'):
        raise RuntimeError('This adapter is intended for a dedicated Railway test service')
    # Strix tool paths use /workspace; persistence belongs to this dedicated service.
    manifest=manifest.model_copy(update={'root':'/workspace'},deep=True)
    client=UnixLocalSandboxClient()
    session=await client.create(manifest=manifest,options=UnixLocalSandboxClientOptions(exposed_ports=exposed_ports))
    inner=session._inner
    original=inner._resolved_exec_context
    async def filtered_context(self):
        env,cwd=await original()
        allowed={'PATH','HOME','LANG','LC_ALL','TERM','TMPDIR','SSL_CERT_FILE','SSL_CERT_DIR','REQUESTS_CA_BUNDLE','NODE_EXTRA_CA_CERTS','PYTHONUNBUFFERED','HOST_GATEWAY','STRIX_DISABLE_PROXY','PERSONA_HELPER_URL','PERSONA_HELPER_TOKEN','http_proxy','https_proxy','ALL_PROXY','NO_PROXY'}
        return {k:v for k,v in env.items() if k in allowed or k.startswith('AGENT_BROWSER_')},cwd
    inner._resolved_exec_context=types.MethodType(filtered_context,inner)
    await session.start()
    if caido_wanted(exposed_ports):
        await start_caido(session,caido_port())
    return client,session

# Strix's session manager expects the sandbox image's docker-entrypoint.sh to have started Caido.
# This backend runs no entrypoint, so start it here with the same flags (guest login is what
# Strix's bootstrap uses). Proxy variables are removed so Caido does not proxy through itself.
DEFAULT_CAIDO_PORT=48080

def caido_port():
    port=int(os.environ.get('STRIX_CAIDO_PORT') or DEFAULT_CAIDO_PORT)
    if not 1024<port<65536:
        raise ValueError('STRIX_CAIDO_PORT must be between 1025 and 65535')
    return port

def caido_wanted(exposed_ports):
    return caido_port() in tuple(exposed_ports or ())

def caido_start_script(port):
    return f'''set -u
port_open() {{ (exec 3<>/dev/tcp/127.0.0.1/{port}) 2>/dev/null; }}
if ! port_open; then
  mkdir -p "$HOME/.local/share/caido"
  setsid env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY -u all_proxy \\
    caido-cli --listen 127.0.0.1:{port} --allow-guests --no-logging --no-open \\
    --import-ca-cert /app/certs/ca.p12 --import-ca-cert-pass "" >"$HOME/caido.log" 2>&1 </dev/null &
fi
mkdir -p "$HOME/.pki/nssdb"
certutil -N -d "sql:$HOME/.pki/nssdb" --empty-password >/dev/null 2>&1 || true
certutil -A -n "Testing Root CA" -t "C,," -i /app/certs/ca.crt -d "sql:$HOME/.pki/nssdb" >/dev/null 2>&1 || true
for _ in $(seq 120); do
  if curl -s --noproxy '*' -m 3 -X POST -H 'Content-Type: application/json' \\
       --data '{{"query":"mutation{{loginAsGuest{{token{{accessToken}}}}}}"}}' \\
       http://127.0.0.1:{port}/graphql | grep -q '"accessToken":"'; then exit 0; fi
  sleep 0.5
done
echo "Caido guest login unavailable" >&2; tail -20 "$HOME/caido.log" >&2 2>/dev/null
exit 1
'''

async def start_caido(session,port):
    result=await session.exec('bash','-c',caido_start_script(port),timeout=90)
    if not result.ok():
        raise RuntimeError('Caido did not start with guest login in the Railway sandbox')

def register():
    # Strix 1.8.1 hard-codes Caido on 48080; point this process's Strix at its own port instead.
    from strix.runtime import session_manager
    from strix.tools.proxy import caido_api
    port=caido_port()
    session_manager._CONTAINER_CAIDO_PORT=port
    caido_api._DEFAULT_CAIDO_URL=f'http://127.0.0.1:{port}'
    register_backend('railway_local',railway_local)
