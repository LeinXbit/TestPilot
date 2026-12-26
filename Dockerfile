# syntax=docker/dockerfile:1

FROM node:20-alpine AS frontend-build
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim AS runtime
ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATABASE_URL=sqlite:////app/data/testpilot.db \
    KNOWLEDGE_DIR=/app/knowledge_base \
    REPORTS_DIR=/app/reports \
    RUNS_DIR=/app/runs \
    ADMIN_TOKEN_FILE=/app/data/admin_token \
    SECRET_KEY_FILE=/app/data/secret.key

WORKDIR /app
RUN groupadd --system testpilot \
    && useradd --system --gid testpilot --home-dir /app --shell /usr/sbin/nologin testpilot \
    && mkdir -p /app/data /app/runs /app/reports /app/knowledge_base/custom \
    && chown -R testpilot:testpilot /app

COPY pyproject.toml README.md alembic.ini ./
COPY backend ./backend
COPY mock_api ./mock_api
COPY knowledge_base ./knowledge_base
COPY migrations ./migrations
COPY --from=frontend-build /app/frontend/dist ./frontend/dist
RUN pip install --no-cache-dir --index-url "$PIP_INDEX_URL" .

COPY --chown=testpilot:testpilot docker/entrypoint.sh /usr/local/bin/testpilot-entrypoint
RUN chmod +x /usr/local/bin/testpilot-entrypoint

USER testpilot
EXPOSE 8000
VOLUME ["/app/data", "/app/runs", "/app/reports", "/app/knowledge_base/custom"]

ENTRYPOINT ["testpilot-entrypoint"]
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]