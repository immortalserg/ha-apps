FROM node:24-bookworm AS pwa-builder
ARG XIBO_PWA_SHA=c36f27361c6b9abdc8fda54d0aecd0073f24df00
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates python3 \
    && rm -rf /var/lib/apt/lists/*
RUN git clone https://github.com/xiboplayer/xiboplayer.git /src \
    && git -C /src checkout "${XIBO_PWA_SHA}"
WORKDIR /src
COPY patch-player-http.py /tmp/patch-player-http.py
COPY patch-player-transport.py /tmp/patch-player-transport.py
RUN npm install --global pnpm@10.27.0 \
    && pnpm install --frozen-lockfile \
    && pnpm --filter @xiboplayer/crypto add --save-exact node-forge@1.3.3 \
    && python3 /tmp/patch-player-http.py \
    && node --input-type=module -e 'import {createPublicKey,createPrivateKey,webcrypto} from "node:crypto"; import {generateRsaKeyPair} from "./packages/crypto/src/rsa.js"; Object.defineProperty(globalThis,"crypto",{value:{getRandomValues:webcrypto.getRandomValues.bind(webcrypto)},configurable:true}); const k=await generateRsaKeyPair(); if (!createPublicKey(k.publicKeyPem).equals(createPublicKey(createPrivateKey(k.privateKeyPem)))) process.exit(1);' \
    && python3 /tmp/patch-player-transport.py \
    && pnpm run build:pwa \
    && test -f packages/pwa/dist/index.html

FROM node:24-bookworm-slim
WORKDIR /opt/xibo-player
COPY --from=pwa-builder /src /opt/xibo-player
COPY run.mjs .
RUN node --check run.mjs
LABEL io.hass.type="app" io.hass.version="0.1.6" io.hass.arch="amd64"
EXPOSE 8089 8091 8092 8093 8094 8095 8096 8097 8098
CMD ["node","run.mjs"]
