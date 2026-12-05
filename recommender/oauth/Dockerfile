FROM node:24-alpine

RUN apk upgrade --no-cache && mkdir -p -m 0700 /data && chown node:node /data
WORKDIR /app

COPY oauth/package.json oauth/package-lock.json ./oauth/
RUN npm ci --prefix oauth --omit=dev --ignore-scripts --no-audit --no-fund && npm cache clean --force

COPY oauth/client.mjs oauth/labeler.mjs oauth/server.mjs oauth/service.mjs oauth/state.mjs ./oauth/
COPY public/labels/catalog.js ./public/labels/catalog.js

ARG GIT_SHA=unknown
ARG BUILD_TIME=unknown
ENV GIT_SHA=$GIT_SHA BUILD_TIME=$BUILD_TIME
USER node
EXPOSE 3001
CMD ["node", "--max-old-space-size=64", "oauth/server.mjs"]
