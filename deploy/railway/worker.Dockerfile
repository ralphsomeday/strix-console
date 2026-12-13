FROM ghcr.io/usestrix/strix-sandbox:1.4.2@sha256:3f1bf575830745935d8102aadcf70de66e4c3df174ecc375c715c51bf81ca719
USER root
WORKDIR /opt/console
COPY requirements.txt ./
RUN python3 -m venv /opt/controller && /opt/controller/bin/pip install --no-cache-dir -r requirements.txt && \
    curl -fL https://github.com/usestrix/strix/releases/download/v1.8.1/strix_agent-1.8.1-py3-none-manylinux_2_17_x86_64.whl -o /tmp/strix_agent-1.8.1-py3-none-manylinux_2_17_x86_64.whl && \
    echo '29b2fbd750454aaa17fbff44a79ad436c7ab6ec62ec79891f1d3c0eb359b3e8a  /tmp/strix_agent-1.8.1-py3-none-manylinux_2_17_x86_64.whl' | sha256sum -c - && \
    python3 -m venv /opt/strix && /opt/strix/bin/pip install --no-cache-dir /tmp/strix_agent-1.8.1-py3-none-manylinux_2_17_x86_64.whl openai-agents==0.19.0 && \
    rm -f /tmp/*.whl /etc/sudoers.d/pentester && sed -i '/pentester.*NOPASSWD/d' /etc/sudoers && \
    (setcap -r /usr/lib/nmap/nmap || true) && \
    chmod 644 /app/certs/ca.p12
COPY runtime /opt/railgenius
RUN printf '#!/bin/sh\nexec /opt/strix/bin/python /opt/railgenius/cli.py "$@"\n' > /usr/local/bin/strix && chmod 755 /usr/local/bin/strix && install -m 755 /opt/railgenius/persona /usr/local/bin/persona && strix --help > /dev/null && \
    ln -s "$(/opt/strix/bin/python -c 'import os,strix;print(os.path.dirname(strix.__file__))')/skills" /opt/strix-skills && test -f /opt/strix-skills/vulnerabilities/idor.md
COPY app ./app
COPY tests/fixture_scan.py tests/railway_smoke.py ./tests/
ENV STRIX_SKILLS_ROOT=/opt/strix-skills
ENV PATH=/opt/controller/bin:/home/pentester/.npm-global/bin:/home/pentester/go/bin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    APP_ENV=production PORT=8080 WORKER_DATA_DIR=/var/lib/strix-worker STRIX_RUNTIME_BACKEND=railway_local \
    STRIX_TELEMETRY_DISABLED=1 OPENAI_AGENTS_DISABLE_TRACING=1
ENTRYPOINT []
CMD ["sh","-c","exec /opt/controller/bin/python -m uvicorn --app-dir /opt/console app.worker:create_app --factory --host 0.0.0.0 --port ${PORT:-8080} --no-access-log"]
