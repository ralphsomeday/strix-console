// Strix Console on Railway: Console, Worker, Keycloak and Railway's managed Postgres.
//
// Preview with `railway config plan`; apply with `railway config apply`.
// WARNING: this file describes the WHOLE project. Applying it removes any service,
// volume or variable on the linked environment that is not declared here.
// Always run `railway config plan` against the target environment first.
// Do NOT apply this file to an existing production project that still has the old
// custom Postgres, its volume or the old Worker volume: apply would delete them.
import { defineRailway, empty, github, postgres, project, service } from "railway/iac";

const REPO = "ralphsomeday/strix-console";
// Branch Railway builds from; set STRIX_DEPLOY_BRANCH when planning/applying a test branch.
const BRANCH = process.env.STRIX_DEPLOY_BRANCH ?? "main";
// STRIX_SOURCE=upload: no repo source; code is deployed with `railway up --service <name>`.
const SOURCE = process.env.STRIX_SOURCE === "upload" ? empty() : github(REPO, { branch: BRANCH });

// Generated once and then kept: re-generating SETTINGS_ENCRYPTION_KEY would make
// stored provider keys unreadable, and re-generating SESSION_SECRET logs everyone out.
const secret = (bytes = 48) => ({ value: `\${{secret(${bytes})}}`, preserveExisting: true });
// Operator-controlled settings: the value here is only the first-deploy default.
const operator = (value: string) => ({ value, preserveExisting: true });

export default defineRailway(() => {
  // Railway's own Postgres: Data tab, backups and connection info in the dashboard.
  const db = postgres("Postgres");

  // Bootstrap is the only service with the Postgres superuser URL. It is not public:
  // it creates the keycloak, strix_web and strix_worker roles and databases, then exits.
  // The other services restart until their database exists.
  const Bootstrap = service("Bootstrap", {
    source: SOURCE,
    build: { builder: "DOCKERFILE", dockerfilePath: "deploy/railway/api.Dockerfile" },
    start: "python -m deploy.railway.bootstrap_db",
    replicas: 1,
    deploy: { restartPolicyType: "ON_FAILURE", restartPolicyMaxRetries: 10 },
    env: {
      ADMIN_DATABASE_URL: db.env.DATABASE_URL,
      KEYCLOAK_DB_PASSWORD: secret(),
      CONSOLE_DB_PASSWORD: secret(),
      WORKER_DB_PASSWORD: secret(),
    },
  });

  const Console = service("Console", {
    source: SOURCE,
    build: { builder: "DOCKERFILE", dockerfilePath: "deploy/railway/api.Dockerfile" },
    healthcheck: "/healthz",
    healthcheckTimeout: 300,
    replicas: 1,
    deploy: { restartPolicyType: "ON_FAILURE", restartPolicyMaxRetries: 10 },
    env: {
      APP_ENV: "production",
      PORT: "8080",
      PUBLIC_BASE_URL: "https://${{RAILWAY_PUBLIC_DOMAIN}}",
      WORKSPACE_NAME: "Strix Console",
      DATABASE_URL: "postgresql://strix_web:${{Bootstrap.CONSOLE_DB_PASSWORD}}@${{Postgres.RAILWAY_PRIVATE_DOMAIN}}:5432/strix_web",
      OIDC_ISSUER: "https://${{Keycloak.RAILWAY_PUBLIC_DOMAIN}}/realms/strix",
      OIDC_CLIENT_ID: "strix-console",
      OIDC_CLIENT_SECRET: secret(),
      SESSION_SECRET: secret(),
      SETTINGS_ENCRYPTION_KEY: secret(32),
      // Seals persona secrets and inbox credentials; keep it stable or saved personas become unreadable.
      PERSONA_SECRET: secret(48),
      WORKER_TOKEN: secret(),
      WORKER_URL: "http://${{Worker.RAILWAY_PRIVATE_DOMAIN}}:8080",
      SCAN_ALLOWED_HOSTS: operator(""),
      MAX_SCAN_BUDGET_USD: operator("50"),
      MAX_SCAN_MINUTES: operator("240"),
      MAX_AGENT_TURNS: operator("500"),
      // Scans one Worker runs at once (1-8), the combined budget of running scans, and queue length.
      MAX_CONCURRENT_SCANS: operator("1"),
      MAX_TOTAL_RUNNING_BUDGET: operator("50"),
      MAX_QUEUED_SCANS: operator("5"),
      // Persona test inboxes for email sign-in links. mailtm: free public disposable inboxes (no key).
      // testmail / mailosaur: paid private inboxes (set their key). webhook: mail for your own domain
      // forwarded to /inbound/<INBOUND_SECRET> (see deploy/inbound/README.md).
      INBOX_PROVIDER: operator("mailtm"),
      INBOUND_SECRET: secret(40),
      INBOUND_DOMAIN: operator(""),
      TESTMAIL_API_KEY: operator(""),
      TESTMAIL_NAMESPACE: operator(""),
      MAILOSAUR_API_KEY: operator(""),
      MAILOSAUR_SERVER: operator(""),
    },
  });

  // One replica by default. Jobs are leased from Postgres, so replicas may be raised: each
  // replica runs up to MAX_CONCURRENT_SCANS scans and a stopped replica's scans are recovered.
  const Worker = service("Worker", {
    source: SOURCE,
    build: { builder: "DOCKERFILE", dockerfilePath: "deploy/railway/worker.Dockerfile" },
    healthcheck: "/healthz",
    healthcheckTimeout: 300,
    replicas: 1,
    deploy: { restartPolicyType: "ON_FAILURE", restartPolicyMaxRetries: 10 },
    env: {
      APP_ENV: "production",
      PORT: "8080",
      DATABASE_URL: "postgresql://strix_worker:${{Bootstrap.WORKER_DB_PASSWORD}}@${{Postgres.RAILWAY_PRIVATE_DOMAIN}}:5432/strix_worker",
      WORKER_TOKEN: "${{Console.WORKER_TOKEN}}",
      SCAN_ALLOWED_HOSTS: "${{Console.SCAN_ALLOWED_HOSTS}}",
      MAX_SCAN_BUDGET_USD: "${{Console.MAX_SCAN_BUDGET_USD}}",
      MAX_SCAN_MINUTES: "${{Console.MAX_SCAN_MINUTES}}",
      MAX_AGENT_TURNS: "${{Console.MAX_AGENT_TURNS}}",
      MAX_CONCURRENT_SCANS: "${{Console.MAX_CONCURRENT_SCANS}}",
      MAX_TOTAL_RUNNING_BUDGET: "${{Console.MAX_TOTAL_RUNNING_BUDGET}}",
      MAX_QUEUED_SCANS: "${{Console.MAX_QUEUED_SCANS}}",
      ASSESSMENTS_PAUSED: operator("0"),
      CONSOLE_INTERNAL_URL: "http://${{Console.RAILWAY_PRIVATE_DOMAIN}}:${{Console.PORT}}",
      TESTMAIL_API_KEY: "${{Console.TESTMAIL_API_KEY}}",
      MAILOSAUR_API_KEY: "${{Console.MAILOSAUR_API_KEY}}",
    },
  });

  // Keycloak 26 serves /health/* on management port 9000, which Railway does not probe,
  // so the health check waits for the imported realm on the public port instead.
  const Keycloak = service("Keycloak", {
    source: SOURCE,
    build: { builder: "DOCKERFILE", dockerfilePath: "deploy/railway/keycloak.Dockerfile" },
    healthcheck: "/realms/strix",
    healthcheckTimeout: 300,
    replicas: 1,
    deploy: { restartPolicyType: "ALWAYS" },
    env: {
      PORT: "8080",
      KC_DB_URL: "jdbc:postgresql://${{Postgres.RAILWAY_PRIVATE_DOMAIN}}:5432/keycloak",
      KC_DB_USERNAME: "keycloak",
      KC_DB_PASSWORD: "${{Bootstrap.KEYCLOAK_DB_PASSWORD}}",
      KC_HOSTNAME: "https://${{RAILWAY_PUBLIC_DOMAIN}}",
      KC_BOOTSTRAP_ADMIN_USERNAME: "admin",
      KC_BOOTSTRAP_ADMIN_PASSWORD: secret(),
      JAVA_OPTS_KC_HEAP: "-XX:MaxRAMPercentage=70",
      STRIX_PUBLIC_BASE_URL: "https://${{Console.RAILWAY_PUBLIC_DOMAIN}}",
      STRIX_OIDC_CLIENT_SECRET: "${{Console.OIDC_CLIENT_SECRET}}",
      STRIX_INITIAL_OPERATOR_USERNAME: "operator",
      STRIX_INITIAL_OPERATOR_PASSWORD: secret(24),
    },
  });

  return project("Strix Console", {
    // Set by operators in the dashboard, never by this file.
    variables: { ignore: ["GITHUB_*", "LLM_API_KEY", "STRIX_LLM"] },
    resources: [db, Bootstrap, Console, Worker, Keycloak],
  });
});
