FROM nginx:1.30-alpine

RUN apk upgrade --no-cache && mkdir -p -m 0755 /usr/share/nginx/html/starfleetjobs/labels

COPY --chmod=644 nginx.conf /etc/nginx/conf.d/default.conf
COPY --chmod=644 public/index.html public/styles.css public/catalog.js public/share-code.js public/appview.js public/recommender.js /usr/share/nginx/html/starfleetjobs/
COPY --chmod=644 public/antonio-700.woff2 public/antonio-OFL.txt public/starfleet-jobs-share.png /usr/share/nginx/html/starfleetjobs/
COPY --chmod=644 public/labels/index.html public/labels/catalog.js public/labels/picker.js public/labels/signin.js public/labels/lookup.js /usr/share/nginx/html/starfleetjobs/labels/

ARG GIT_SHA=unknown
ARG BUILD_TIME=unknown
RUN mkdir -p /usr/share/nginx/health && \
    printf '{"status":"ok","build_sha":"%s","build_time":"%s"}\n' "$GIT_SHA" "$BUILD_TIME" \
        > /usr/share/nginx/health/healthz.json
