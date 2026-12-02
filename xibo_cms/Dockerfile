# Experimental packaging of official Xibo CMS as a Home Assistant app.
# Repack the upstream root filesystem rather than inheriting its VOLUME
# declarations: automatic anonymous volumes would otherwise lose app data.
# Open-source browser playback engine (AGPL-3.0-or-later, xiboplayer).
# Pin to an upstream commit so releases are reproducible.
FROM node:24-bookworm AS pwa-builder
ARG XIBO_PWA_SHA=c36f27361c6b9abdc8fda54d0aecd0073f24df00
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates python3 \
    && rm -rf /var/lib/apt/lists/*
RUN git clone https://github.com/xiboplayer/xiboplayer.git /src \
    && git -C /src checkout "${XIBO_PWA_SHA}"
WORKDIR /src
COPY patch-player-http.py /tmp/patch-player-http.py
COPY patch-player-proxy.py /tmp/patch-player-proxy.py
RUN npm install --global pnpm@10.27.0 \
    && pnpm install --frozen-lockfile \
    && pnpm --filter @xiboplayer/crypto add --save-exact node-forge@1.3.3 \
    && python3 /tmp/patch-player-http.py \
    && node --input-type=module -e 'import {createPublicKey,createPrivateKey,webcrypto} from "node:crypto"; import {generateRsaKeyPair} from "./packages/crypto/src/rsa.js"; Object.defineProperty(globalThis,"crypto",{value:{getRandomValues:webcrypto.getRandomValues.bind(webcrypto)},configurable:true}); const k=await generateRsaKeyPair(); if (!createPublicKey(k.publicKeyPem).equals(createPublicKey(createPrivateKey(k.privateKeyPem)))) process.exit(1);' \
    && python3 /tmp/patch-player-proxy.py \
    && pnpm run build:pwa \
    && test -f packages/pwa/dist/index.html

FROM ghcr.io/xibosignage/xibo-cms:2026.11.88 AS upstream

FROM ghcr.io/xibosignage/xibo-xmr:1.5 AS xmr

FROM debian:trixie-slim
COPY --from=upstream / /

# PWA runs on the CMS origin; it can access XMDS without browser CORS workarounds.
COPY --from=pwa-builder /src/packages/pwa/dist/ /var/www/cms/web/player/pwa/
COPY --from=pwa-builder /src/LICENSE /var/www/cms/web/player/pwa/COPYING-AGPL-3.0

COPY --from=xmr /usr/local/ /usr/local/
COPY --from=xmr /opt/xmr /opt/xmr
COPY --from=pwa-builder /usr/local/bin/node /usr/local/bin/node
COPY --from=pwa-builder /src /opt/xibo-player
COPY player-proxy.mjs /opt/xibo-player/player-proxy.mjs
COPY --from=xmr /entrypoint.sh /usr/local/bin/xmr-entrypoint.sh

RUN apt-get update && apt-get install -y --no-install-recommends python3 libzmq5 libev4 libxml2 libssl3t64 libcurl4t64 libonig5 libsqlite3-0 util-linux libstdc++6 \
    && rm -rf /var/lib/apt/lists/* \
    && a2enmod proxy proxy_http \
    && printf '%s\n' 'ProxyPreserveHost On' 'ProxyPass /player/api/v2/layouts/ http://127.0.0.1:8765/player/api/v2/layouts/' 'ProxyPass /player/api/v2/media/ http://127.0.0.1:8765/player/api/v2/media/' 'ProxyPass /player/api/v2/widgets/ http://127.0.0.1:8765/player/api/v2/widgets/' 'ProxyPass /player/api/v2/dependencies/ http://127.0.0.1:8765/player/api/v2/dependencies/' 'ProxyPass /store/ http://127.0.0.1:8765/store/' 'ProxyPass /system/lan-ip http://127.0.0.1:8765/system/lan-ip' > /etc/apache2/conf-available/xibo-player-proxy.conf \
    && a2enconf xibo-player-proxy \
    && mkdir -p /data/xibo \
    && rm -rf /var/www/cms/library /var/www/cms/custom /var/www/backup \
              /var/www/cms/web/userscripts /var/www/cms/ca-certs \
    && ln -s /data/xibo/library /var/www/cms/library \
    && ln -s /data/xibo/custom /var/www/cms/custom \
    && ln -s /data/xibo/backup /var/www/backup \
    && ln -s /data/xibo/userscripts /var/www/cms/web/userscripts \
    && ln -s /data/xibo/ca-certs /var/www/cms/ca-certs

# The upstream image normally supplies this environment via Docker metadata;
# copying its filesystem does not copy image ENV metadata.
ENV PATH=/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin \
    CMS_DEV_MODE=false \
    INSTALL_TYPE=docker \
    MYSQL_HOST=mysql \
    MYSQL_PORT=3306 \
    MYSQL_DATABASE=cms \
    MYSQL_USER=cms \
    MYSQL_PASSWORD=none \
    MYSQL_BACKUP_ENABLED=false \
    MYSQL_ATTR_SSL_CA=none \
    MYSQL_ATTR_SSL_VERIFY_SERVER_CERT=true \
    XMR_HOST=127.0.0.1 \
    XMR_SOCKETS_WS=127.0.0.1:8080 \
    XMR_SOCKETS_API=127.0.0.1:8081 \
    XMR_SOCKETS_ZM_PORT=9505 \
    XMR_PHP_MEMORY_LIMIT=256M \
    CMS_SERVER_NAME=localhost \
    CMS_ALIAS=none \
    CMS_USE_MEMCACHED=false \
    MEMCACHED_HOST=memcached \
    MEMCACHED_PORT=11211 \
    CMS_QUICK_CHART_URL=http://cms-quickchart:3400 \
    CMS_USAGE_REPORT=false \
    XTR_ENABLED=true \
    CMS_SMTP_SERVER=localhost:25 \
    CMS_SMTP_USERNAME=none \
    CMS_SMTP_PASSWORD=none \
    CMS_SMTP_USE_TLS=NO \
    CMS_SMTP_USE_STARTTLS=NO \
    CMS_SMTP_REWRITE_DOMAIN=localhost \
    CMS_SMTP_HOSTNAME=localhost \
    CMS_SMTP_FROM_LINE_OVERRIDE=YES \
    CMS_SMTP_FROM=none \
    CMS_PHP_SESSION_GC_MAXLIFETIME=1440 \
    CMS_PHP_POST_MAX_SIZE=2G \
    CMS_PHP_UPLOAD_MAX_FILESIZE=2G \
    CMS_PHP_MAX_EXECUTION_TIME=300 \
    CMS_PHP_MEMORY_LIMIT=256M \
    CMS_PHP_CLI_MAX_EXECUTION_TIME=0 \
    CMS_PHP_CLI_MEMORY_LIMIT=256M \
    CMS_PHP_COOKIE_SECURE=Off \
    CMS_PHP_COOKIE_HTTP_ONLY=On \
    CMS_PHP_COOKIE_SAMESITE=Lax \
    CMS_APACHE_START_SERVERS=2 \
    CMS_APACHE_MIN_SPARE_SERVERS=5 \
    CMS_APACHE_MAX_SPARE_SERVERS=10 \
    CMS_APACHE_MAX_REQUEST_WORKERS=60 \
    CMS_APACHE_MAX_CONNECTIONS_PER_CHILD=300 \
    CMS_APACHE_TIMEOUT=30 \
    CMS_APACHE_OPTIONS_INDEXES=false \
    CMS_APACHE_SERVER_TOKENS=OS \
    CMS_APACHE_LOG_REQUEST_TIME=false \
    OPENSSL_CONF=/etc/ssl/openssl-legacy.cnf

LABEL io.hass.type="app" \
      io.hass.version="0.2.7" \
      io.hass.arch="amd64" \
      org.opencontainers.image.source="https://github.com/immortalserg/ha-apps"

COPY run.py /usr/local/bin/ha-xibo-run.py
COPY admin.php /usr/local/bin/ha-xibo-admin.php
RUN grep -Fxq 'exec /usr/local/bin/httpd-foreground' /entrypoint.sh \
    && sed -i '/^exec \/usr\/local\/bin\/httpd-foreground$/i /usr/bin/php /usr/local/bin/ha-xibo-admin.php || exit 1' /entrypoint.sh \
    && /usr/bin/php -l /usr/local/bin/ha-xibo-admin.php

RUN /usr/bin/php -r 'exit(extension_loaded("pdo_mysql") ? 0 : 1);' \
    && /usr/local/bin/php -r 'exit(extension_loaded("zmq") && extension_loaded("ev") ? 0 : 1);' \
    && test "$(command -v php)" = /usr/bin/php

EXPOSE 80 9505
CMD ["python3", "/usr/local/bin/ha-xibo-run.py"]
