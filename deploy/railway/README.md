# Railway deployment

Four services: PostgreSQL (private, persistent), Keycloak (HTTPS), private serial Strix worker (persistent reports), and Console (HTTPS). The first authenticated deployment keeps the UI and session API on one origin; free CDN separation remains a separate integration task.

Keycloak variables `KC_BOOTSTRAP_ADMIN_USERNAME` and `KC_BOOTSTRAP_ADMIN_PASSWORD` bootstrap a temporary master-realm administrator on an empty database. Copy them from Keycloak → Variables in Railway. Create a permanent MFA-protected administrator and remove the temporary account afterward. Changing these variables later does not rotate an existing account.

`STRIX_INITIAL_OPERATOR_USERNAME` / `STRIX_INITIAL_OPERATOR_PASSWORD` initialize the separate application operator, who must change password and enroll MFA. These are first-boot credentials, not permanent default passwords. `STRIX_OIDC_CLIENT_SECRET` is referenced by both Keycloak and Console, and never enters static files.

All database, session, worker and operator secrets are generated separately per installation. Do not copy test secrets between installs or put values into this repository.

Worker has no public domain. No LLM key is included. Without an explicit provider model/key, the real assessment button stays disabled. `FIXTURE_EXECUTOR=1` is test-only and must not be used in a real deployment.

These Dockerfiles are deployment candidates until exact Railway builds and first-login paths pass. Runtime adapter limitations and missing real AI validation remain documented in the root README.

The owner preview uses the same pinned official Keycloak image directly after its Docker build stalled fetching the base. Its start command generates `/opt/keycloak/data/import/strix-realm.json` from `STRIX_REALM_IMPORT_B64`, which contains environment placeholders, then starts with `--import-realm`. The image's inherited HTTP/database/proxy environment must be explicitly configured when using that direct-image path. Realm imports do not overwrite existing realms.

Console additionally requires a generated `SETTINGS_ENCRYPTION_KEY` of at least 32 random characters. LLM keys entered through the UI are encrypted in PostgreSQL and separate per operator. The variable is a server-side storage-encryption secret, not an LLM provider key.

## Sign-in length

A sign-in ends after 1 hour without activity, and after eight hours at most. To change the idle time, set `SESSION_IDLE_MINUTES` (15 to 120) on **Console** and on **Keycloak** (for example `${{Console.SESSION_IDLE_MINUTES}}` on Keycloak), then redeploy both. On every start Keycloak sets its own idle timeout to the same value; its log shows `Sign-ins end after 60 minutes without activity.` It uses the same temporary administrator as the custom-domain step below.

## Custom domain

To serve the Console on your own domain (for example `strix.example.com`):

1. In Railway, open Console → Settings → Networking, add the custom domain and create the DNS record Railway shows. Wait until the domain is active.
2. Redeploy **Console**, then **Keycloak**. Railway fills in `RAILWAY_PUBLIC_DOMAIN` when a service deploys, and adding a domain does not redeploy anything by itself.
3. On every start, Keycloak points the `strix-console` client's callback and allowed origin at the Console's current address (`STRIX_PUBLIC_BASE_URL`). Its log shows `Console sign-in set to https://strix.example.com.`
4. Sign in on the new address from now on. The `*.up.railway.app` address keeps serving the Console, but sign-in returns you to the custom domain.

The automatic step signs in with `KC_BOOTSTRAP_ADMIN_USERNAME` and `KC_BOOTSTRAP_ADMIN_PASSWORD`. If you removed that temporary administrator (as recommended above) or changed its password, Keycloak's log says `Could not sign in to Keycloak…` and the callback is left as it was. Then add it by hand: Keycloak admin console → realm `strix` → Clients → `strix-console`, add `https://<your-domain>/auth/callback` to Valid redirect URIs and `https://<your-domain>` to Web origins, and save.

A custom domain for Keycloak itself works the same way: add it on the Keycloak service, then redeploy Keycloak and Console so `KC_HOSTNAME` and the Console's `OIDC_ISSUER` use it. Everyone signs in again afterwards.

## Updates

Each release of Strix Console is a merge to the `main` branch of this repository, published as a [GitHub Release](https://github.com/ralphsomeday/strix-console/releases) with notes on what changed. The Console tells you when one is out: **vX available** under the version in the sidebar and in the Settings heading. Click it to read **What's new**: the notes of every release newer than yours, newest first, and the update steps. It asks GitHub at most every 6 hours and sends nothing about your deployment; set `UPDATE_CHECK_DISABLED=1` on the Console service to turn that off. If a workspace has Slack connected (Settings → Integrations), its channel also gets one message per release, with the steps below and links to the notes. For an email on each release, watch this repository on GitHub (Watch → Custom → Releases).

Your deployment does not change by itself:

1. Railway shows **New version of the upstream repo available** on each service built from this repository (Console, Worker, Keycloak, Bootstrap). **Check for updates** in a service's Settings → Source looks for one straight away.
2. Click **Update** on each of those services. Update the **Worker** only when no assessment is running, because updating restarts it and stops the scan in progress. If Claude starts assessments or keeps schedules, update the Worker first: from 0.24.0 the Console refuses those starts while the Worker is older.
3. Read the release notes in the pull request for steps that need you, such as a redeploy after adding a custom domain.

Auto deploy is not available on these services: they build from this repository, and only its owner can give Railway access to it. That is deliberate for a tool that runs scans: nothing changes until you choose.

If you want every change to deploy on its own, **Eject** (Settings → Source → Upstream Repo) copies this repository into your own GitHub account, and you can then turn on auto deploy from your copy. After ejecting you no longer get update notices; you bring in new releases yourself by merging from this repository into your copy.
