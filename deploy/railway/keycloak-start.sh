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
exec "${KC_SH:-/opt/keycloak/bin/kc.sh}" start --optimized --import-realm
