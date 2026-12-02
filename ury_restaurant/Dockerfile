FROM debian:bookworm-slim
ENV DEBIAN_FRONTEND=noninteractive
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl git python3 python3-dev python3-venv python3-pip \
    build-essential pkg-config libmariadb-dev libffi-dev libssl-dev \
    mariadb-client redis-server nginx supervisor jq gosu rsync \
    fontconfig fonts-dejavu-core wkhtmltopdf libjpeg-dev zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*
ARG NODE_VERSION=22.16.0
RUN curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.xz" -o /tmp/node.tar.xz \
    && apt-get update && apt-get install -y --no-install-recommends xz-utils \
    && tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1 \
    && rm /tmp/node.tar.xz && npm install -g yarn@1.22.22 \
    && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv /opt/bench-cli && /opt/bench-cli/bin/pip install --no-cache-dir frappe-bench \
    && useradd --create-home --shell /bin/bash frappe
ENV PATH="/opt/bench-cli/bin:$PATH"
USER frappe
WORKDIR /home/frappe
RUN bench init --frappe-branch version-15 --python /usr/bin/python3 --skip-redis-config-generation frappe-bench
WORKDIR /home/frappe/frappe-bench
RUN bench get-app --branch version-15 erpnext https://github.com/frappe/erpnext.git \
    && bench get-app --branch version-15 hrms https://github.com/frappe/hrms.git \
    && bench get-app --branch version-2 ury https://github.com/ury-erp/ury.git \
    && bench build
USER root
EXPOSE 8080
# Runtime initialization and service configuration are added in the next stage.
