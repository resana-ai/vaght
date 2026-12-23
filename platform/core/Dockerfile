# syntax=docker/dockerfile:1.7
# Resana Core: one image, five roles (serve, worker, scheduler, agents, migrate).
#   docker build --secret id=ca,src=$CA_BUNDLE --build-arg MIRROR=mirror.gcr.io -t resana-core .
# CA_BUNDLE (a PEM file, optional) is trusted during the build only, for TLS-intercepting proxies;
# MIRROR replaces docker.io for base images.
ARG PYTHON_VERSION=3.14
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.5
ARG MIRROR=docker.io

FROM ${UV_IMAGE} AS uv

FROM ${MIRROR}/library/python:${PYTHON_VERSION}-slim AS build
COPY --from=uv /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=secret,id=ca,required=false \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    if [ -s /run/secrets/ca ]; then export SSL_CERT_FILE=/run/secrets/ca; fi && \
    uv sync --locked --no-dev --no-install-project
COPY pyproject.toml uv.lock README.md* ./
COPY src src
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=secret,id=ca,required=false \
    if [ -s /run/secrets/ca ]; then export SSL_CERT_FILE=/run/secrets/ca; fi && \
    uv sync --locked --no-dev --no-editable

FROM ${MIRROR}/library/python:${PYTHON_VERSION}-slim AS runtime
ARG APT_PACKAGES="libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core fonts-noto-core tesseract-ocr tesseract-ocr-eng tesseract-ocr-fas"
ARG VERSION=dev
ARG REVISION=unknown
LABEL org.opencontainers.image.title="resana-core" \
      org.opencontainers.image.vendor="Resana" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.licenses="LicenseRef-Proprietary"
RUN --mount=type=secret,id=ca,required=false \
    if [ -s /run/secrets/ca ]; then \
      printf 'Acquire::https::CaInfo "/run/secrets/ca";\n' > /etc/apt/apt.conf.d/99ca; \
    fi && \
    apt-get update && \
    apt-get install --yes --no-install-recommends ${APT_PACKAGES} && \
    rm -rf /var/lib/apt/lists/* /etc/apt/apt.conf.d/99ca && \
    rm -rf /usr/local/lib/python3*/site-packages/pip /usr/local/lib/python3*/site-packages/pip-* \
      /usr/local/lib/python3*/ensurepip /usr/local/bin/pip* && \
    groupadd --system --gid 10001 core && \
    useradd --system --uid 10001 --gid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin core && \
    install -d -o 10001 -g 10001 /var/lib/resana-core/files
COPY --from=build --chown=10001:10001 /opt/venv /opt/venv
COPY --chown=10001:10001 alembic.ini /app/alembic.ini
COPY --chown=10001:10001 migrations /app/migrations
COPY --chown=10001:10001 prompts /app/prompts
COPY --chown=10001:10001 deploy/products /app/deploy/products
ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    XDG_CACHE_HOME=/tmp/cache \
    CORE_MIGRATIONS_ROOT=/app \
    CORE_PROMPTS_DIR=/app/prompts \
    CORE_PRODUCT_MANIFESTS=/app/deploy/products \
    CORE_STORAGE_PATH=/var/lib/resana-core/files
WORKDIR /app
USER 10001:10001
EXPOSE 8080 8019 8020 8029 2525
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=6 \
  CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('CORE_HEALTH_PORT', '8080') + os.environ.get('CORE_HEALTH_PATH', '/readyz'), timeout=2)"]
ENTRYPOINT ["resana-core"]
CMD ["serve", "--port", "8080"]
