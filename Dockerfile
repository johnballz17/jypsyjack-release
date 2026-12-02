# ============================================================
#   Jypsy Jack's Shack v7 - Dockerfile for Ubuntu / Linux
# ============================================================
FROM python:3.11-slim

LABEL maintainer="Jypsy Jack's Shack Team"
LABEL version="1.7.0"

ENV PYTHONUNBUFFERED=1 \
    JYPSYJACK_DATA_DIR=/var/lib/jypsyjack \
    PORT=3000

# Install runtime dependencies (sqlite3, curl)
RUN apt-get update && \
    apt-get install -y --no-install-recommends sqlite3 curl git && \
    rm -rf /var/lib/apt/lists/*

# Create application & persistent data directories
WORKDIR /app
RUN mkdir -p /var/lib/jypsyjack

# Copy application assets
COPY . /app

EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD curl -f http://127.0.0.1:3000/version.json || exit 1

VOLUME ["/var/lib/jypsyjack"]

CMD ["python3", "launcher.py", "--server", "--port", "3000"]
