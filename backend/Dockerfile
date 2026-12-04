# syntax=docker/dockerfile:1
# To-Let backend image (versions checked 2026-11-04, ADR-0001).
#   base -> runtime OS packages + locked runtime dependencies
#   dev  -> + test/lint tools; used by docker-compose.yml (runserver with autoreload)
#   prod -> the code baked in, gunicorn + WhiteNoise, never root (ADR-0010 D-58; scripts/deploy)

FROM ghcr.io/astral-sh/uv:0.13.7 AS uv

FROM python:3.14.10-slim-trixie AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_NO_CACHE=1

# GeoDjango needs GEOS, PROJ and GDAL. The Django 6.1 docs recommend these Debian packages.
RUN apt-get update \
    && apt-get install -y --no-install-recommends binutils libproj-dev gdal-bin \
    && rm -rf /var/lib/apt/lists/*

# Video clips -> 720p H.264 (ADR-0004). Debian's ffmpeg (7.1.5 on 2026-11-05) has libx264 and
# gets Debian security updates on every rebuild. Its own layer, so the GDAL layer stays cached.
# Large (~450 MB, mostly GPU/display libraries that Debian's package depends on).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY --from=uv /uv /usr/local/bin/uv

# Run as a normal user, never root.
RUN useradd --create-home --uid 1000 app
WORKDIR /app

COPY requirements.txt ./
RUN uv pip install --system --require-hashes -r requirements.txt

FROM base AS dev
COPY requirements-dev.txt ./
RUN uv pip install --system --require-hashes -r requirements-dev.txt
# The source code is bind-mounted at /app by docker-compose.yml.
USER app
EXPOSE 8000
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]

FROM base AS prod
# The production (and demo server) image: no test tools, the code inside the image. At start
# (docker/start.sh web): migrations, the bucket, the areas, the cache table, the static files
# (compressed, served by WhiteNoise), then gunicorn. Settings come from the server's env.
COPY --chown=app:app . .
# collectstatic writes the compressed files here at every start (docker/start.sh).
RUN mkdir -p staticfiles && chown app:app staticfiles
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=5 \
    CMD ["python", "docker/healthcheck.py"]
CMD ["sh", "docker/start.sh", "web"]
