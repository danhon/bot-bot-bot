FROM node:24-alpine

RUN apk upgrade --no-cache && apk add --no-cache font-dejavu
WORKDIR /app

COPY share/package.json share/package-lock.json ./share/
RUN npm ci --prefix share --omit=dev && npm cache clean --force

COPY public/catalog.js public/share-code.js ./public/
COPY share/server.cjs share/card.cjs share/antonio-700.ttf public/antonio-OFL.txt ./share/

ARG GIT_SHA=unknown
ARG BUILD_TIME=unknown
ENV GIT_SHA=$GIT_SHA BUILD_TIME=$BUILD_TIME

USER node
EXPOSE 3000
CMD ["node", "--max-old-space-size=48", "share/server.cjs"]
