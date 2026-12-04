# Multi-stage build for optimized image size.
# Base image is pinned by digest; Dependabot proposes digest updates.
FROM python:3.14-slim@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604 AS builder

# Install dependencies in builder stage
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --user --require-hashes -r requirements.txt

# Final production image
FROM python:3.14-slim@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604 AS runtime

# Python runtime optimizations: unbuffered logs, no .pyc files.
# MALLOC_ARENA_MAX caps glibc's per-thread malloc arenas, which otherwise keep freed image
# buffers from the worker threads and let memory creep towards the container limit.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MALLOC_ARENA_MAX=2

# Drop pip and the ensurepip wheels: unused at runtime, and their vendored packages
# (urllib3, msgpack, setuptools) are the image's only scanner findings.
# Apply pending Debian security updates first: the upstream image can lag behind fixed
# packages (e.g. zlib1g), which the Trivy image scan rejects. Builds skip the layer cache
# for this stage (--no-cache-filter runtime) so the upgrade runs every time.
# Then create the non-root user. Python dependencies come from the builder.
RUN apt-get update && \
    apt-get upgrade -y --no-install-recommends && \
    rm -rf /var/lib/apt/lists/* && \
    python -m pip uninstall --yes --no-input pip && \
    rm -rf /usr/local/lib/python3.*/ensurepip && \
    useradd -m -u 1000 appuser && \
    mkdir -p /app && \
    chown -R appuser:appuser /app

# Set working directory
WORKDIR /app

# Copy dependencies from builder
COPY --from=builder --chown=appuser:appuser /root/.local /home/appuser/.local

# Copy application code, gunicorn config and OpenAPI spec
COPY --chown=appuser:appuser main.py codes.py gs1.py signing.py observability.py gunicorn.conf.py \
    openapi.json ./
COPY --chown=appuser:appuser static ./static
COPY --chown=appuser:appuser LICENSE THIRD_PARTY_NOTICES.md ./

# Set PATH for user-installed packages
ENV PATH=/home/appuser/.local/bin:$PATH

# Switch to non-root user (appuser; numeric so platforms can verify it is not root)
USER 1000:1000

# Expose port
EXPOSE 8080

# Health check (internal port is always 8080; matched by compose PORT env)
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8080/health').read()"]

# Run application — gunicorn reads bind/workers/timeout from gunicorn.conf.py
CMD ["gunicorn", "--config", "gunicorn.conf.py", "main:app"]
