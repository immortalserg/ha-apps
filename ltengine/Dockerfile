FROM rust:1.98-bookworm AS builder
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates clang cmake g++ pkg-config libssl-dev && rm -rf /var/lib/apt/lists/*
RUN git clone --recursive https://github.com/LibreTranslate/LTEngine.git /build && cd /build && git checkout dc95a4d7e7e5531b1fdaa59528121afcffb8b3f0 && git submodule update --init --recursive
WORKDIR /build
RUN sed -i '/("en", "", "English"),/a\    ("lb", "", "Luxembourgish"),' ltengine/src/languages.rs && cargo build --locked --release -p ltengine
FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends python3 ca-certificates libssl3 libgomp1 libstdc++6 && rm -rf /var/lib/apt/lists/*
COPY --from=builder /build/target/release/ltengine /usr/local/bin/ltengine
COPY start.py /start.py
COPY download.py /download.py
ENV HF_HOME=/data/models
ENTRYPOINT ["python3","/start.py"]
