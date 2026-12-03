FROM node:22-bookworm-slim

RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund \
    && mkdir -p /data \
    && chown node:node /data
COPY server.mjs atcute-labeler-sqlite.mjs private-socket.mjs ./

ARG GIT_SHA=dev
ENV GIT_SHA=$GIT_SHA NODE_ENV=production
USER node
EXPOSE 3000
CMD ["node", "server.mjs"]
