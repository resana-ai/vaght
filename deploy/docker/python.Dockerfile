# syntax=docker/dockerfile:1
# One image recipe for every Python app of this repo; choose the app with --build-arg APP=api.
ARG MIRROR=docker.io

FROM ghcr.io/astral-sh/uv:0.13.5@sha256:32a7bb39b496babbd997b0a39a4d66c126bdaf5661b302bf6f06abda8deca6ff AS uv

FROM ${MIRROR}/library/python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS build
COPY --from=uv /uv /uvx /bin/
ARG APP=api
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
# 1) third-party dependencies only: cached until uv.lock changes
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=apps,target=apps \
    --mount=type=bind,source=packages,target=packages \
    uv sync --locked --no-dev --package "vaght-${APP}" --no-install-workspace
# 2) the app and workspace packages, installed non-editable
COPY pyproject.toml uv.lock ./
COPY apps ./apps
COPY packages/py-common ./packages/py-common
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --package "vaght-${APP}" --no-editable

FROM ${MIRROR}/library/python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS runtime
ARG APP=api
LABEL org.opencontainers.image.source="https://github.com/resana-ai/vaght" \
      org.opencontainers.image.vendor="Resana AI" \
      org.opencontainers.image.licenses="LicenseRef-Proprietary"
RUN python -m pip uninstall --yes --quiet pip \
 && groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin app
COPY --from=build --chown=10001:10001 /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 VAGHT_ENV=prod
USER 10001:10001
EXPOSE 8000
ENTRYPOINT ["python", "-m"]
CMD ["vaght_api"]
