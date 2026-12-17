# PuspaBot demo image: one container, one FastAPI process, SQLite.
#
# Stage 1 builds the React PWA (apps/pwa -> dist). Stage 2 is a slim
# Python runtime with only requirements-demo.txt (no torch/ML stack;
# embeddings degrade to the hash fallback and /health says so).
# Without the built dist the app falls back to Jinja templates, so
# the dist is copied to apps/pwa/dist — the exact path
# puspa/pwa/app.py resolves (BASE_DIR/apps/pwa/dist).
#
# Run:  docker build -t puspabot-demo . && docker run --rm -p 8000:8000 puspabot-demo
# Port: honours $PORT (Render sets it); defaults to 8000.
# Data: SQLite + vault live under /home/puspa/.puspa — mount a volume
# there if you want demo data to survive restarts.

# ---- Stage 1: build the PWA -------------------------------------------
FROM node:22-bookworm-slim AS pwa-build
WORKDIR /build/apps/pwa
COPY apps/pwa/package.json apps/pwa/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/pwa/ ./
RUN npm run build

# ---- Stage 2: slim Python runtime --------------------------------------
FROM python:3.12-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app \
    HOME=/home/puspa \
    PUSPA_HOME=/home/puspa/.puspa \
    PUSPA_SQLITE_PATH=/home/puspa/.puspa/puspa.db \
    PUSPA_DEMO_MODE=1 \
    PUSPA_SERVE_MODE=local \
    PORT=8000

WORKDIR /app

COPY requirements-demo.txt ./
RUN pip install --no-cache-dir -r requirements-demo.txt

# App code. demo/ has no __init__.py (namespace package), which is
# why PYTHONPATH=/app above matters.
COPY puspa/ ./puspa/
COPY demo/ ./demo/
COPY --from=pwa-build /build/apps/pwa/dist ./apps/pwa/dist

# Non-root user; data dir owned by it so SQLite can write.
RUN useradd --uid 10001 --create-home --home-dir /home/puspa puspa \
    && mkdir -p /home/puspa/.puspa \
    && chown -R puspa:puspa /home/puspa /app
USER puspa

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD-SHELL python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8000')+'/health', timeout=4)"

# Shell form on purpose: ${PORT} must expand at container start
# (Render assigns the port). exec keeps uvicorn as PID 1 for signals.
CMD ["sh", "-c", "exec uvicorn puspa.pwa.app:create_app --factory --host 0.0.0.0 --port ${PORT:-8000}"]
