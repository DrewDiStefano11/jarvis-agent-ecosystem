FROM node:22-bookworm-slim AS web
WORKDIR /build
COPY apps/web/package.json apps/web/pnpm-lock.yaml ./
RUN npm install -g pnpm@11 && pnpm install --frozen-lockfile
COPY apps/web/src ./src
COPY apps/web/vite.config.ts apps/web/lab.html apps/web/tsconfig*.json ./
RUN pnpm exec vite build --mode lab

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 JARVIS_PROVIDER_LAB=1
WORKDIR /srv/apps/api
COPY apps/api/pyproject.toml apps/api/alembic.ini ./
COPY apps/api/app ./app
COPY apps/api/migrations ./migrations
RUN pip install --no-cache-dir '.[lab]' && useradd --create-home lab
COPY --from=web /build/dist-lab /srv/apps/web/dist-lab
USER lab
CMD ["python", "-m", "app.provider_lab"]
