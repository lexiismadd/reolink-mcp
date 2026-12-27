# ──────────────────────────────── builder ────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /build

# Non-editable install so the entry point is properly registered.
COPY pyproject.toml ./
COPY src/ ./src/
RUN pip install --no-cache-dir --prefix=/install .

# ──────────────────────────────── runtime ────────────────────────────────
FROM python:3.11-slim

WORKDIR /app

# Copy installed packages and console scripts from the builder.
COPY --from=builder /install /usr/local

RUN groupadd -r reolink && useradd -r -g reolink -d /app -s /sbin/nologin reolink \
    && mkdir -p /app && chown -R reolink:reolink /app

USER reolink

ENV PYTHONUNBUFFERED=1

# Runtime configuration (set at docker run / docker-compose time):
#   REOLINK_USERNAME      device account (usually 'admin')
#   REOLINK_PASSWORD      device password
#   REOLINK_HOST          single IP or host[:port]
#   REOLINK_HOSTS / REOLINK_IPS  JSON array or comma/whitespace-separated list
#   REOLINK_PORT          default port for hosts without an explicit port
#   REOLINK_HTTP_PORT     HTTP/web-API port; fallback default when no explicit port
#   REOLINK_PORTS         JSON array or list of ports, applied positionally
#   REOLINK_BC_PORT       Baichuan port for hub/battery channels (default 9000)
#   REOLINK_HTTPS         true|false — force HTTPS (default: auto)
#   REOLINK_TIMEOUT       per-request timeout seconds (default 30)
#   REOLINK_STREAM        default stream profile: main|sub (default sub)
#   REOLINK_MCP_TOOL_MODE meta|direct (default meta — progressive disclosure)
#   REOLINK_MCP_TRANSPORT stdio (default) | sse | streamable-http
#   REOLINK_MCP_LOG_LEVEL DEBUG|INFO|WARNING|ERROR|CRITICAL

ENTRYPOINT ["reolink-mcp"]
