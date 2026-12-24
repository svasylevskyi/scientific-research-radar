FROM node:22-bookworm-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ENV VITE_API_URL=/api/v1
# The same verified image supports single-host development and split production.
RUN npm run build && npm run build:split
FROM caddy:2-alpine
COPY --from=build /app/dist /srv/single
COPY --from=build /app/dist-split /srv/split
COPY Caddyfile /etc/caddy/Caddyfile
