# Railway runtime adapter

These files are the integration source used by the separately validated Strix 1.8.1 Railway core prototype. They are not yet wired into the dashboard worker image. `cli.py` expects installation under `/opt/railgenius`, as in the earlier runtime prototype. Do not treat this directory alone as a deployable complete stack.

Official engine wheel: https://github.com/usestrix/strix/releases/download/v1.8.1/strix_agent-1.8.1-py3-none-manylinux_2_17_x86_64.whl

SHA256: 29b2fbd750454aaa17fbff44a79ad436c7ab6ec62ec79891f1d3c0eb359b3e8a

Toolbase: ghcr.io/usestrix/strix-sandbox:1.4.2@sha256:3f1bf575830745935d8102aadcf70de66e4c3df174ecc375c715c51bf81ca719

Sandbox SDK dependency validated with the engine: openai-agents==0.19.0.

The local backend executes tools in the dedicated worker service. It is not a Docker sandbox or a hostile-tenant security boundary. The runtime probe contacts only its own loopback HTTP test server. No entrypoint runs in this backend, so `railway_backend.py` starts Caido itself with the entrypoint's flags (guest login, testing CA) and the Worker reaps each scan user's leftover processes.

`persona` (installed as `/usr/local/bin/persona` in the Worker image) is how agents sign in as a persona. It asks the
Worker's loopback helper, using the scan's own `PERSONA_HELPER_URL` and `PERSONA_HELPER_TOKEN`, for one value at a time:
`persona list`, `persona password NAME`, `persona code NAME` (current TOTP code; the seed never leaves the Worker),
`persona session NAME` and `persona link NAME` (newest sign-in link from the persona's test inbox since the scan started;
waits up to `PERSONA_LINK_WAIT` seconds, default 60). Each value is scrubbed from stored output.
