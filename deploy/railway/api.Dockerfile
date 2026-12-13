FROM node:24-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend ./
RUN npm run build
FROM python:3.14-slim@sha256:03d49e06b761277805c529646a538515c22d7b1e2240fc62b704b0e027a2ae2e
WORKDIR /opt/console
COPY requirements.txt ./
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core && rm -rf /var/lib/apt/lists/* && \
    pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home console
COPY app ./app
COPY --from=frontend /frontend/dist ./app/static
COPY VERSION ./VERSION
COPY deploy/railway/bootstrap_db.py ./deploy/railway/bootstrap_db.py
USER 10001
ENV APP_ENV=production PORT=8080
CMD ["sh","-c","exec uvicorn app.web:create_app --factory --host 0.0.0.0 --port ${PORT:-8080} --no-access-log"]
