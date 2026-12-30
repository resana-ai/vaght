# syntax=docker/dockerfile:1
# One image recipe for every Next.js app of this repo; choose the app with --build-arg APP=web.
ARG MIRROR=docker.io

FROM ${MIRROR}/library/node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f AS base
RUN apk add --no-cache 'gcompat=~1.1.0' && npm install --global pnpm@12.14.0
WORKDIR /repo

FROM base AS deps
ARG APP=web
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml .pnpmfile.cjs ./
COPY apps/${APP}/package.json apps/${APP}/
COPY packages/ts-config/package.json packages/ts-config/
COPY packages/ui/package.json packages/ui/
# The copied manifests already select the app and its workspace dependencies.
RUN --mount=type=cache,id=pnpm,target=/root/.local/share/pnpm/store \
    pnpm install --frozen-lockfile

FROM deps AS build
ARG APP=web
COPY packages ./packages
COPY apps/${APP} ./apps/${APP}
ENV NEXT_TELEMETRY_DISABLED=1
RUN pnpm --filter "${APP}" build

FROM ${MIRROR}/library/node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f AS runtime
# Refresh BusyBox and its matching applets without changing the Node runtime.
RUN apk add --no-cache --upgrade 'busybox>=1.38.0-r12'
ARG APP=web
LABEL org.opencontainers.image.source="https://github.com/resana-ai/vaght" \
      org.opencontainers.image.vendor="Resana AI" \
      org.opencontainers.image.licenses="LicenseRef-Proprietary"
ENV NODE_ENV=production ENVIRONMENT=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0 APP=${APP}
WORKDIR /app
RUN rm -rf /usr/local/lib/node_modules /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack \
    /usr/local/bin/yarn /usr/local/bin/yarnpkg /opt/yarn* \
 && addgroup -S -g 10001 app && adduser -S -u 10001 -G app app
COPY --from=build --chown=10001:10001 /repo/apps/${APP}/.next/standalone ./
COPY --from=build --chown=10001:10001 /repo/apps/${APP}/.next/static ./apps/${APP}/.next/static
COPY --from=build --chown=10001:10001 /repo/apps/${APP}/public ./apps/${APP}/public
USER 10001
EXPOSE 3000
CMD ["sh", "-c", "exec node apps/${APP}/server.js"]
