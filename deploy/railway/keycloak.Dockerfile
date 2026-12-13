# Pre-build Keycloak for Postgres and health checks once, at image build time.
# Without this, plain `kc.sh start` re-runs this build on every boot, which
# took minutes on small Railway containers.
FROM quay.io/keycloak/keycloak:26.8.2@sha256:b12c63c23040beff917078db3d32acfefae21383dc96362cd4b47dd7a9e3ec43 AS builder
ENV KC_DB=postgres KC_HEALTH_ENABLED=true
RUN /opt/keycloak/bin/kc.sh build

FROM quay.io/keycloak/keycloak:26.8.2@sha256:b12c63c23040beff917078db3d32acfefae21383dc96362cd4b47dd7a9e3ec43
COPY --from=builder /opt/keycloak/ /opt/keycloak/
COPY deploy/railway/strix-realm.json /opt/keycloak/data/import/strix-realm.json
# Build-time options must match the builder stage; the rest are runtime options.
ENV KC_DB=postgres KC_HEALTH_ENABLED=true KC_HTTP_ENABLED=true KC_PROXY_HEADERS=xforwarded KC_HOSTNAME_STRICT=true KC_HTTP_PORT=8080
COPY --chmod=755 deploy/railway/keycloak-start.sh /opt/keycloak/bin/strix-start.sh
ENTRYPOINT ["/opt/keycloak/bin/strix-start.sh"]
