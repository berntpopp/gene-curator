# Base images are pinned by digest; Dependabot (docker ecosystem) bumps tag and digest together.
FROM node:24-alpine@sha256:116b800c3754b440ee0aa3ed2f20f5bf3d99a554bfd9adeea09ea8017f6e85f5 AS build-stage
WORKDIR /app

# Dependencies first: this layer is reused until the lockfile changes
COPY package*.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund

COPY . .

# Empty = same origin (/api/v1 on the page's host); set an origin only for a split API host
ARG VITE_API_BASE_URL=
# Quick-login buttons expose seeded credentials: never on by default in a production image
ARG VITE_ENABLE_DEV_LOGIN=false
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
ENV VITE_ENABLE_DEV_LOGIN=$VITE_ENABLE_DEV_LOGIN
RUN npm run build

# alpine-slim: no curl/njs, so fewer packages to patch
FROM nginx:alpine-slim@sha256:c293b28729906d97fa5302fce3bd79bd27a3ea9a5d9604e21c6ff0ebf14549fc AS production-stage
COPY --from=build-stage /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/nginx.conf
# Run as the image's unprivileged nginx user: it only needs its cache dir and pid file.
# Docker allows non-root binds below 1024 (net.ipv4.ip_unprivileged_port_start=0), so port 80 stays.
# Base digests lag Alpine security fixes (busybox, openssl); CI busts this layer's cache daily
RUN apk upgrade --no-cache \
    && chown -R nginx:nginx /var/cache/nginx \
    && touch /run/nginx.pid && chown nginx:nginx /run/nginx.pid
USER nginx
EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
