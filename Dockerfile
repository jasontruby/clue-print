FROM debian:12-slim

ENV PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Single minimal runtime layer for linux/amd64 (ffmpeg supports optional direct
# RTSPS snapshots when ENABLE_CAMERA_SNAPSHOTS=true). Install Python packages
# from prebuilt binary wheels via ephemeral python3-pip, then purge pip so build
# tooling is excluded from the runtime image.
COPY api/requirements.txt /app/api/requirements.txt
RUN apt-get update && apt-get install -y --no-install-recommends \
    bash \
    ca-certificates \
    ffmpeg \
    nginx \
    python3 \
    python3-pip \
    supervisor \
    && pip3 install --no-cache-dir --break-system-packages --only-binary=Pillow -r /app/api/requirements.txt \
    && apt-get purge -y --auto-remove python3-pip \
    && rm -rf /var/lib/apt/lists/*

# Dedicated non-root user (UID/GID 1000 matches standard Linux host accounts so
# chmod 600 config/printers.json remains readable when owned by UID 1000).
RUN groupadd --gid 1000 clueprint \
    && useradd --uid 1000 --gid 1000 --home-dir /app --no-create-home --shell /usr/sbin/nologin clueprint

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
