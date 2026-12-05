FROM alexxit/go2rtc:1.9.4 AS go2rtc

FROM debian:12-slim

# Install dependencies (go2rtc binary is staged for opt-in cameras gated by app.go2rtc_runner;
# cameras remain disabled and go2rtc stays STOPPED by default per SEC-04 / NET-03).
RUN apt-get update && apt-get install -y \
    bash \
    nginx \
    supervisor \
    python3 \
    python3-pip \
    && rm -rf /var/lib/apt/lists/*

# Dedicated non-root user (UID/GID 1000 matches standard Linux host accounts so
# chmod 600 config/printers.json remains readable when owned by UID 1000).
RUN groupadd --gid 1000 clueprint \
    && useradd --uid 1000 --gid 1000 --home-dir /app --no-create-home --shell /usr/sbin/nologin clueprint

ENV PYTHONDONTWRITEBYTECODE=1

# Set working directory
WORKDIR /app

# Copy go2rtc binary from the official multi-arch image (root-owned, executable by clueprint).
COPY --from=go2rtc /usr/local/bin/go2rtc /usr/local/bin/go2rtc
RUN chmod 0755 /usr/local/bin/go2rtc

# Install Python dependencies for the status API
COPY api/requirements.txt /app/api/requirements.txt
RUN pip3 install --no-cache-dir --break-system-packages -r /app/api/requirements.txt

# Copy the read-only status service, hardened helpers, dashboard, and runtime config.
# Application files stay owned by root:root so the runtime user cannot modify code or config.
COPY api/ /app/api/
COPY app/ /app/app/
COPY www/ /app/web/
COPY nginx.conf /etc/nginx/nginx.conf
COPY supervisord.conf /etc/supervisor/supervisord.conf

# Remove Debian's default site config and prepare least-privilege runtime directories:
# - /app/config stays root-owned (read-only mount point for printers.json, SEC-05)
# - /app/data, /var/log/supervisor, /var/log/nginx, and /var/lib/nginx are writable by clueprint
RUN rm -f /etc/nginx/sites-enabled/default \
    && rm -rf /var/log/nginx/* \
    && chmod 644 /etc/nginx/nginx.conf /etc/supervisor/supervisord.conf \
    && mkdir -p /app/config /app/data /var/log/supervisor /var/log/nginx /var/lib/nginx \
    && chown root:root /app/config \
    && chmod 755 /app/config \
    && chown -R clueprint:clueprint /app/data /var/log/supervisor /var/log/nginx /var/lib/nginx \
    && chmod 750 /app/data

USER clueprint

# Verify nginx config syntax and non-root writable paths at build time.
RUN /usr/sbin/nginx -t -c /etc/nginx/nginx.conf -e /var/log/nginx/error.log \
    && rm -rf /tmp/nginx.pid /tmp/nginx_* /var/log/nginx/*

# Only nginx is published by docker-compose; the status API stays on loopback.
EXPOSE 8080
CMD ["/usr/bin/supervisord", "-c", "/etc/supervisor/supervisord.conf"]
