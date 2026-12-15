#!/bin/sh
# Start Keycloak only once both public URLs are real. Keycloak's --import-realm never
# overwrites an existing realm, so importing with an empty Console domain would leave
# broken redirect URIs for good. Exiting here makes Railway restart Keycloak until
# the Console and Keycloak domains have been generated.
for url in "$STRIX_PUBLIC_BASE_URL" "$KC_HOSTNAME"; do
  case "$url" in
    https://?*) ;;
    *) echo "Waiting for a public domain: generate domains for Console and Keycloak (got '$url')." >&2; sleep "${KC_WAIT_SECONDS:-10}"; exit 1 ;;
  esac
done

CONSOLE_URL=${STRIX_PUBLIC_BASE_URL%/}
case "$CONSOLE_URL" in
  *[!A-Za-z0-9.:/-]*) echo "STRIX_PUBLIC_BASE_URL must be a plain https:// address (got '$STRIX_PUBLIC_BASE_URL')." >&2; exit 1 ;;
esac

# The realm import sets the Console's callback only at first start. Point the
# strix-console client at the Console's current address on every start, so adding a
# custom domain only needs a redeploy of Console and Keycloak. The realm's idle timeout is
# set the same way, from SESSION_IDLE_MINUTES.
sync_console_client() {
  kcadm=${KCADM:-/opt/keycloak/bin/kcadm.sh}
  cfg=$(mktemp)
  tries=0
  until "$kcadm" config credentials --config "$cfg" --server "http://localhost:${KC_HTTP_PORT:-8080}" \
      --realm master --user "$KC_BOOTSTRAP_ADMIN_USERNAME" --password "$KC_BOOTSTRAP_ADMIN_PASSWORD" >/dev/null 2>&1; do
    tries=$((tries + 1))
    if [ "$tries" -ge "${KC_SYNC_TRIES:-60}" ]; then
      echo "Could not sign in to Keycloak as KC_BOOTSTRAP_ADMIN_USERNAME with KC_BOOTSTRAP_ADMIN_PASSWORD; the Console callback was not updated. Add $CONSOLE_URL/auth/callback to the strix-console client by hand." >&2
      rm -f "$cfg"; return 1
    fi
    sleep "${KC_SYNC_DELAY:-5}"
  done
  id=$("$kcadm" get clients --config "$cfg" -r strix -q clientId=strix-console --fields id --format csv --noquotes 2>/dev/null)
  if [ -n "$id" ] && "$kcadm" update "clients/$id" --config "$cfg" -r strix \
      -s "redirectUris=[\"$CONSOLE_URL/auth/callback\"]" -s "webOrigins=[\"$CONSOLE_URL\"]" >/dev/null 2>&1; then
    echo "Console sign-in set to $CONSOLE_URL." >&2
  else
    echo "Could not update the strix-console client; the Console callback was not changed." >&2
  fi
  # Sign-ins end after SESSION_IDLE_MINUTES without activity (default 60, kept to 15-120), as in the Console.
  idle=${SESSION_IDLE_MINUTES:-60}
  case "$idle" in ''|*[!0-9]*) idle=60 ;; esac
  [ "$idle" -lt 15 ] && idle=15
  [ "$idle" -gt 120 ] && idle=120
  if "$kcadm" update realms/strix --config "$cfg" -s "ssoSessionIdleTimeout=$((idle * 60))" >/dev/null 2>&1; then
    echo "Sign-ins end after $idle minutes without activity." >&2
  else
    echo "Could not update the sign-in idle timeout in Keycloak." >&2
  fi
  rm -f "$cfg"
}

sync_console_client &
exec "${KC_SH:-/opt/keycloak/bin/kc.sh}" start --optimized --import-realm
