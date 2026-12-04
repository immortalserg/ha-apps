FROM python:3.11-bookworm
ENV DEBIAN_FRONTEND=noninteractive PATH=/opt/node/bin:$PATH
RUN apt-get update && apt-get install -y --no-install-recommends mariadb-server mariadb-client redis-server nginx supervisor git curl ca-certificates build-essential pkg-config libmariadb-dev libffi-dev libssl-dev libjpeg-dev zlib1g-dev libldap2-dev libsasl2-dev libpq-dev libxml2-dev libxslt1-dev libpango1.0-dev libcairo2-dev libgif-dev librsvg2-dev wkhtmltopdf cron jq gosu && rm -rf /var/lib/apt/lists/*
RUN mkdir -p /opt/node && curl -fsSL https://nodejs.org/dist/v22.16.0/node-v22.16.0-linux-x64.tar.xz | tar -xJ --strip-components=1 -C /opt/node && npm install -g yarn@1.22.22
RUN pip install --no-cache-dir frappe-bench && useradd -m -s /bin/bash frappe
USER frappe
WORKDIR /home/frappe
RUN bench init --frappe-branch version-15 --skip-redis-config-generation --no-procfile frappe-bench
WORKDIR /home/frappe/frappe-bench
RUN bench get-app --branch version-15 erpnext https://github.com/frappe/erpnext.git && bench get-app --branch version-15 hrms https://github.com/frappe/hrms.git && bench get-app --branch version-2 ury https://github.com/ury-erp/ury.git && bench build
USER root
COPY run.sh /run.sh
COPY supervisord.conf /etc/supervisor/restaurant.conf
COPY nginx.conf /etc/nginx/sites-enabled/default
RUN chmod +x /run.sh
EXPOSE 8075
ENTRYPOINT ["/run.sh"]
