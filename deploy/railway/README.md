# Railway deployment

Four services: PostgreSQL (private, persistent), Keycloak (HTTPS), private serial Strix worker (persistent reports), and Console (HTTPS). The first authenticated deployment keeps the UI and session API on one origin; free CDN separation remains a separate integration task.

Keycloak variables `KC_BOOTSTRAP_ADMIN_USERNAME` and `KC_BOOTSTRAP_ADMIN_PASSWORD` bootstrap a temporary master-realm administrator on an empty database. Copy them from Keycloak → Variables in Railway. Create a permanent MFA-protected administrator and remove the temporary account afterward. Changing these variables later does not rotate an existing account.

`STRIX_INITIAL_OPERATOR_USERNAME` / `STRIX_INITIAL_OPERATOR_PASSWORD` initialize the separate application operator, who must change password and enroll MFA. These are first-boot credentials, not permanent default passwords. `STRIX_OIDC_CLIENT_SECRET` is referenced by both Keycloak and Console, and never enters static files.

All database, session, worker and operator secrets are generated separately per installation. Do not copy test secrets between installs or put values into this repository.

Worker has no public domain. No LLM key is included. Without an explicit provider model/key, the real assessment button stays disabled. `FIXTURE_EXECUTOR=1` is test-only and must not be used in a real deployment.

These Dockerfiles are deployment candidates until exact Railway builds and first-login paths pass. Runtime adapter limitations and missing real AI validation remain documented in the root README.

The owner preview uses the same pinned official Keycloak image directly after its Docker build stalled fetching the base. Its start command generates `/opt/keycloak/data/import/strix-realm.json` from `STRIX_REALM_IMPORT_B64`, which contains environment placeholders, then starts with `--import-realm`. The image's inherited HTTP/database/proxy environment must be explicitly configured when using that direct-image path. Realm imports do not overwrite existing realms.

Console additionally requires a generated `SETTINGS_ENCRYPTION_KEY` of at least 32 random characters. LLM keys entered through the UI are encrypted in PostgreSQL and separate per operator. The variable is a server-side storage-encryption secret, not an LLM provider key.

## Custom domain

To serve the Console on your own domain (for example `strix.example.com`):

1. In Railway, open Console → Settings → Networking, add the custom domain and create the DNS record Railway shows. Wait until the domain is active.
2. Redeploy **Console**, then **Keycloak**. Railway fills in `RAILWAY_PUBLIC_DOMAIN` when a service deploys, and adding a domain does not redeploy anything by itself.
3. On every start, Keycloak points the `strix-console` client's callback and allowed origin at the Console's current address (`STRIX_PUBLIC_BASE_URL`). Its log shows `Console sign-in set to https://strix.example.com.`
4. Sign in on the new address from now on. The `*.up.railway.app` address keeps serving the Console, but sign-in returns you to the custom domain.

The automatic step signs in with `KC_BOOTSTRAP_ADMIN_USERNAME` and `KC_BOOTSTRAP_ADMIN_PASSWORD`. If you removed that temporary administrator (as recommended above) or changed its password, Keycloak's log says `Could not sign in to Keycloak…` and the callback is left as it was. Then add it by hand: Keycloak admin console → realm `strix` → Clients → `strix-console`, add `https://<your-domain>/auth/callback` to Valid redirect URIs and `https://<your-domain>` to Web origins, and save.

A custom domain for Keycloak itself works the same way: add it on the Keycloak service, then redeploy Keycloak and Console so `KC_HOSTNAME` and the Console's `OIDC_ISSUER` use it. Everyone signs in again afterwards.
