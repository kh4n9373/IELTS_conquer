# Built from DEV/. The pages are the same for every processor, so they are built once, natively.
FROM --platform=$BUILDPLATFORM node:24-alpine AS build
WORKDIR /app
COPY package.json package-lock.json tsconfig.base.json ./
COPY frontend/package.json frontend/
RUN npm ci
COPY frontend frontend
RUN npm run build

# The exact version: `timeouts` in the Caddyfile is new and may still change.
FROM caddy:2.11.9-alpine
COPY deploy/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/frontend/dist /srv
