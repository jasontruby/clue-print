FROM debian:12-slim

# Install dependencies (unused streaming-service binary is omitted per SEC-04;
# ffmpeg supports optional direct TLS/RTSP snapshots when ENABLE_CAMERA_SNAPSHOTS=true).
RUN apt-get update && apt-get install -y \
    bash \
    nginx \
    supervisor \
    python3 \
    python3-pip \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Dedicated non-root user (UID/GID 1000 matches standard Linux host accounts so
# chmod 600 config/printers.json remains readable when owned by UID 1000).
RUN groupadd --gid 1000 clueprint \
    && useradd --uid 1000 --gid 1000 --home-dir /app --no-create-home --shell /usr/sbin/nologin clueprint

ENV PYTHONDONTWRITEBYTECODE=1

# Set working directory
WORKDIR /app

# Install Python dependencies for the status API (install jpeg/zlib headers during build
# so Pillow compiles cleanly on architectures without prebuilt PyPI wheels such as linux/arm/v7,
# then purge build headers while retaining the runtime libjpeg shared library).
COPY api/requirements.txt /app/api/requirements.txt
RUN apt-get update && apt-get install -y --no-install-recommends \
    libjpeg62-turbo \
    libjpeg62-turbo-dev \
    zlib1g-dev \
    && pip3 install --no-cache-dir --break-system-packages -r /app/api/requirements.txt \
    && apt-get purge -y --auto-remove libjpeg62-turbo-dev zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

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
