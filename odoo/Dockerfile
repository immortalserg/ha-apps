FROM odoo:19.0
USER root
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-common postgresql-16 gosu && rm -rf /var/lib/apt/lists/*
COPY run.sh /run-odoo.sh
RUN chmod 755 /run-odoo.sh
ENTRYPOINT ["/run-odoo.sh"]
CMD []
