# The file name is the existing Render service's configured build path.
FROM node:22-bookworm-slim AS web
WORKDIR /srv/apps/web
COPY apps/web/package.json apps/web/pnpm-lock.yaml ./
RUN npm install --global pnpm@11.28.5 && pnpm install --frozen-lockfile
COPY apps/web/ ./
RUN pnpm exec vite build --mode resources-hosted

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 JARVIS_RESOURCES_HOSTED=1
WORKDIR /srv/apps/api
COPY apps/api/pyproject.toml apps/api/alembic.ini ./
COPY apps/api/app ./app
COPY apps/api/migrations ./migrations
RUN pip install --no-cache-dir . && useradd --create-home jarvis
COPY --from=web /srv/apps/web/dist /srv/apps/web/dist
USER jarvis
CMD ["python", "-m", "app.provider_configuration.render_resources"]
