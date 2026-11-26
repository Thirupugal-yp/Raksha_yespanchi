# --- UI Build Stage: Build the React + Vite frontend ---
  FROM node:25-alpine3.23@sha256:bdf2cca6fe3dabd014ea60163eca3f0f7015fbd5c7ee1b0e9ccb4ced6eb02ef4 AS ui-builder
  WORKDIR /app

  # Apply latest alpine security patches before installing packages
  RUN apk upgrade --no-cache

  # Copy UI package files and install dependencies
  COPY ui/package*.json ./
  RUN npm ci

  # Copy UI source code
  COPY ui/ ./

  # .env is dockerignored — bake deploy config from compose/CI build-args only.
  ARG SERVER_DOMAIN=
  ARG GATEWAY_BACKEND_URL=
  ARG APP_PORT=
  ARG APP_HOST=0.0.0.0
  ARG UI_PORT=
  ARG GATEWAY_BRAND_NAME=
  ARG GATEWAY_PRODUCT_NAME=
  ARG GATEWAY_PRODUCT_SUBTITLE=
  ARG GATEWAY_COMPANY_NAME=
  ARG GATEWAY_COMPANY_SHORT_NAME=
  ARG GATEWAY_COMPANY_LOGO=
  ARG GATEWAY_FOOTER_COPYRIGHT=
  ARG GATEWAY_FOOTER_SUBTITLE=
  ARG GATEWAY_PROXY_ADDR=
  ARG PAC_HTTP_HOST=
  ARG PAC_HTTP_PORT=
  ARG PROXY_PORT=
  ARG CONTAINER_NAME=
  ARG NETWORK_PROXY_CONTAINER_NAME=
  ARG DOCKER_NETWORK=
  ARG MITM_WEB_PORT=
  ENV SERVER_DOMAIN=$SERVER_DOMAIN \
      GATEWAY_BACKEND_URL=$GATEWAY_BACKEND_URL \
      APP_PORT=$APP_PORT \
      APP_HOST=$APP_HOST \
      UI_PORT=$UI_PORT \
      GATEWAY_BRAND_NAME=$GATEWAY_BRAND_NAME \
      GATEWAY_PRODUCT_NAME=$GATEWAY_PRODUCT_NAME \
      GATEWAY_PRODUCT_SUBTITLE=$GATEWAY_PRODUCT_SUBTITLE \
      GATEWAY_COMPANY_NAME=$GATEWAY_COMPANY_NAME \
      GATEWAY_COMPANY_SHORT_NAME=$GATEWAY_COMPANY_SHORT_NAME \
      GATEWAY_COMPANY_LOGO=$GATEWAY_COMPANY_LOGO \
      GATEWAY_FOOTER_COPYRIGHT=$GATEWAY_FOOTER_COPYRIGHT \
      GATEWAY_FOOTER_SUBTITLE=$GATEWAY_FOOTER_SUBTITLE \
      GATEWAY_PROXY_ADDR=$GATEWAY_PROXY_ADDR \
      PAC_HTTP_HOST=$PAC_HTTP_HOST \
      PAC_HTTP_PORT=$PAC_HTTP_PORT \
      PROXY_PORT=$PROXY_PORT \
      CONTAINER_NAME=$CONTAINER_NAME \
      NETWORK_PROXY_CONTAINER_NAME=$NETWORK_PROXY_CONTAINER_NAME \
      DOCKER_NETWORK=$DOCKER_NETWORK \
      MITM_WEB_PORT=$MITM_WEB_PORT

  # Build UI (skip the copy-build step)
  RUN npm run build-enterprise
  # Skip the copy-build step since we'll copy the files in the Go build stage

  # --- Go Build Stage: Compile the Go binary ---
  FROM golang:1.26.4-alpine3.23@sha256:f23e8b227fb4493eabe03bede4d5a32d04092da71962f1fb79b5f7d1e6c2a17f AS builder
  WORKDIR /build

  # Install dependencies including gcc for CGO and sqlite (with latest security patches)
  RUN apk upgrade --no-cache && \
    apk add --no-cache gcc musl-dev sqlite-dev binutils binutils-gold

  # Set environment for CGO-enabled build (required for go-sqlite3)
  ENV CGO_ENABLED=1 GOOS=linux

  # Copy all local modules
  COPY core/ ./core/
  COPY framework/ ./framework/
  COPY plugins/ ./plugins/
  COPY transports/ ./transports/

  # Set up go workspace to resolve local module dependencies
  RUN go work init && \
    go work use ./core && \
    go work use ./framework && \
    go work use ./plugins/compat && \
    go work use ./plugins/governance && \
    go work use ./plugins/jsonparser && \
    go work use ./plugins/logging && \
    go work use ./plugins/maxim && \
    go work use ./plugins/mocker && \
    go work use ./plugins/otel && \
    go work use ./plugins/prompts && \
    go work use ./plugins/semanticcache && \
    go work use ./plugins/telemetry && \
    go work use ./plugins/guardrails && \
    go work use ./plugins/modelcatalogresolver && \
    go work use ./transports

  # Copy UI build output into transports
  COPY --from=ui-builder /app/out ./transports/gateway-http/ui

  # Build the binary with CGO enabled and static SQLite linking
  ARG VERSION=unknown
  RUN go build \
    -ldflags="-w -s -X main.Version=v${VERSION} -extldflags '-static'" \
    -a -trimpath \
    -tags "sqlite_static" \
    -o /app/main \
    ./transports/gateway-http

  # Verify build succeeded
  RUN test -f /app/main || (echo "Build failed" && exit 1)

  # --- Runtime Stage: Minimal runtime image ---
  FROM alpine:3.23.4@sha256:5b10f432ef3da1b8d4c7eb6c487f2f5a8f096bc91145e68878dd4a5019afde11
  WORKDIR /app

  # Install runtime dependencies for CGO-enabled binary
  # musl: C standard library (required for CGO binaries)
  # libgcc: GCC runtime library
  # ca-certificates: For HTTPS connections
  RUN apk upgrade --no-cache && \
    apk add --no-cache musl libgcc ca-certificates zlib

  # Create data directory and set up user
  COPY --from=builder /app/main .
  COPY deploy/docker/docker-entrypoint.sh /app/docker-entrypoint.sh
  COPY configs/ /app/configs/
  # Guard binaries are not in git; upload them with tools/upload_guard_release.ps1 (or mount the folder).
  COPY apps/browser-guard/release/ /app/release/
  COPY apps/browser-guard/proxy/browser_ai_proxy.py /app/guard-proxy/browser_ai_proxy.py
  COPY apps/browser-guard/proxy/gateway_proxy_parts/ /app/guard-proxy/gateway_proxy_parts/
  COPY apps/browser-guard/agent/*.py /app/guard-agent/
  # gateway_guard_config.json is gitignored (contains secrets);
  # release/ is already copied above, so symlink it from there at runtime.
  RUN if [ -f /app/release/gateway_guard_config.json ]; then cp /app/release/gateway_guard_config.json /app/gateway_guard_config.json; fi


  # Runtime defaults — APP_PORT must come from compose/.env (no hardcoded port).
  ARG ARG_APP_PORT=
  ARG ARG_APP_HOST=0.0.0.0
  ARG ARG_LOG_LEVEL=info
  ARG ARG_LOG_STYLE=json
  ARG ARG_APP_DIR=/app/data

  ENV APP_PORT=$ARG_APP_PORT \
    APP_HOST=$ARG_APP_HOST \
    LOG_LEVEL=$ARG_LOG_LEVEL \
    LOG_STYLE=$ARG_LOG_STYLE \
    APP_DIR=$ARG_APP_DIR

  # Go runtime performance tuning (override at runtime for your workload)
  # GOGC: GC target percentage. Higher = less frequent GC, more memory usage.
  #       Default: 100. For high-throughput with available memory, try 200-400.
  # GOMEMLIMIT: Soft memory limit for Go runtime. Set to ~90% of container memory limit.
  #             Example: "1800MiB" for a 2GB container, "3600MiB" for 4GB.
  #             When set, Go will be more aggressive about GC as it approaches this limit.
  # Note: GOMAXPROCS is automatically detected from cgroup CPU limits via automaxprocs.
  ENV GOGC="" \
    GOMEMLIMIT=""


  RUN mkdir -p "$APP_DIR/logs" && \
    adduser -D -s /bin/sh appuser && \
    chown -R appuser:appuser /app && \
    { [ "$APP_DIR" = "/app" ] || [ "${APP_DIR#/app/}" != "$APP_DIR" ] || chown -R appuser:appuser "$APP_DIR"; } && \
    chmod +x /app/docker-entrypoint.sh
  USER appuser


  # Declare volume for data persistence
  VOLUME ["${APP_DIR}"]
  EXPOSE $APP_PORT

  # Health check for container status monitoring
  # Uses busybox wget (built into alpine) instead of the standalone wget package
  # to avoid CVE-2025-69194; busybox wget supports -q/-O but not --no-verbose/--tries.
  HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:${APP_PORT}/health || exit 1

  # Use entrypoint script that handles volume permissions and argument processing
  ENTRYPOINT ["/app/docker-entrypoint.sh"]
  CMD ["/app/main"]
