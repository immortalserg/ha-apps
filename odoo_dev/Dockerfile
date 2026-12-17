FROM odoo:19.0
USER root
COPY addons /opt/smartrestaurant-addons
COPY run.sh /run-odoo.sh
RUN chmod 755 /run-odoo.sh && command -v setpriv && python3 -c "import psycopg2"
ENTRYPOINT ["/run-odoo.sh"]
CMD []
