# syntax=docker/dockerfile:1.7
#
# reolink-mcp, MCP server for Reolink cameras, Home Hubs and NVRs.
#
# Build:
#   docker build -t reolink-mcp:local .
#
# Run (MCP server over stdio, the default transport):
#   docker run --rm -i \
#     -e REOLINK_USERNAME=admin \
#     -e REOLINK_PASSWORD='your_password' \
#     -e REOLINK_HOST=192.168.1.10 \
#     reolink-mcp:local
#
# Run with several devices (JSON array, or a comma/whitespace separated list):
#   docker run --rm -i \
#     -e REOLINK_USERNAME=admin \
#     -e REOLINK_PASSWORD='your_password' \
#     -e REOLINK_HOSTS='["192.168.1.10","192.168.1.11:8000"]' \
#     reolink-mcp:local
#
# Run with a non-stdio transport (server listens inside the container):
#   docker run --rm -p 8000:8000 \
#     -e REOLINK_USERNAME=admin \
#     -e REOLINK_PASSWORD='your_password' \
#     -e REOLINK_HOST=192.168.1.10 \
#     -e REOLINK_MCP_TRANSPORT=streamable-http \
#     reolink-mcp:local
#
# Never bake credentials into the image, pass them as environment variables
# (or a --env-file) at run time.

# ──────────────────────────────── builder ────────────────────────────────
FROM python:3.11-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

# Non-editable install so the entry point is properly registered.
# README.md is referenced by pyproject (readme = "README.md"), keep it in the build context.
COPY pyproject.toml README.md ./
COPY src/ ./src/
RUN pip install --no-cache-dir --prefix=/install .

# ──────────────────────────────── runtime ────────────────────────────────
FROM python:3.11-slim

LABEL org.opencontainers.image.title="reolink-mcp" \
      org.opencontainers.image.description="MCP server for Reolink cameras, Home Hubs and NVRs" \
      org.opencontainers.image.source="https://github.com/lexiismadd/reolink-mcp" \
      org.opencontainers.image.licenses="MIT"

WORKDIR /app

# Copy installed packages and console scripts from the builder.
COPY --from=builder /install /usr/local

# Run as an unprivileged user.
RUN groupadd -r reolink && useradd -r -g reolink -d /app -s /sbin/nologin reolink \
    && mkdir -p /app && chown -R reolink:reolink /app

USER reolink

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Runtime configuration (set at docker run / docker-compose time):
#   REOLINK_USERNAME      device account (usually 'admin')
#   REOLINK_PASSWORD      device password
#   REOLINK_HOST          single IP or host[:port]
#   REOLINK_HOSTS / REOLINK_IPS  JSON array or comma/whitespace-separated list
#   REOLINK_PORT          default port for hosts without an explicit port
#   REOLINK_HTTP_PORT     HTTP/web-API port; fallback default when no explicit port
#   REOLINK_PORTS         JSON array or list of ports, applied positionally
#   REOLINK_BC_PORT       Baichuan port for hub/battery channels (default 9000)
#   REOLINK_HTTPS         true|false, force HTTPS (default: auto)
#   REOLINK_TIMEOUT       per-request timeout seconds (default 30)
#   REOLINK_STREAM        default stream profile: main|sub (default sub)
#   REOLINK_MCP_TOOL_MODE meta|direct (default meta, progressive disclosure)
#   REOLINK_MCP_TRANSPORT stdio (default) | sse | streamable-http
#   REOLINK_MCP_HOST       bind address for sse / streamable-http (default 0.0.0.0)
#   REOLINK_MCP_PORT       bind port for sse / streamable-http (default 8000)
#   REOLINK_MCP_TLS_CERT   PEM cert chain  ┐ both set = serve HTTPS natively
#   REOLINK_MCP_TLS_KEY    PEM private key ┘ (must be readable by the reolink user)
#   REOLINK_MCP_TLS_KEY_PASSWORD  passphrase for an encrypted private key
#   REOLINK_MCP_API_KEY    optional shared API key for the HTTP transports.
#                          Clients send it as Authorization: Bearer <key> or
#                          X-API-Key: <key>; requests without a valid key are
#                          rejected with 401. stdio transport is unaffected.
#   REOLINK_MCP_LOG_LEVEL DEBUG|INFO|WARNING|ERROR|CRITICAL
#   API_KEY              Bearer token for HTTP transport authentication.
#                        Optional; when set clients must send
#                        Authorization: Bearer <API_KEY> on every request.
#                        Leave empty to run without auth.
#                        Applies only to sse / streamable-http transports;
#                        stdio needs no key.

ENTRYPOINT ["reolink-mcp"]
