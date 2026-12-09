FROM debian:12-slim

# Install dependencies
RUN apt-get update && apt-get install -y \
    bash \
    nginx \
    supervisor \
    python3 \
    python3-pip \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Set working directory
WORKDIR /app

# Install Python dependencies for the status API
COPY api/requirements.txt /app/api/requirements.txt
RUN pip3 install --no-cache-dir --break-system-packages -r /app/api/requirements.txt

# Copy the read-only status service, hardened helpers, dashboard, and runtime config.
COPY api/ /app/api/
COPY app/ /app/app/
COPY www/ /app/web/
COPY config/printers.example.json /app/config/printers.example.json
COPY nginx.conf /etc/nginx/sites-available/default
COPY supervisord.conf /etc/supervisor/conf.d/supervisord.conf

# Only nginx is published by docker-compose; the status API stays internal.
EXPOSE 8080
CMD ["/usr/bin/supervisord", "-c", "/etc/supervisor/conf.d/supervisord.conf"]
