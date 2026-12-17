FROM odoo:20.0
USER root
COPY run.sh /run-odoo.sh
RUN chmod 755 /run-odoo.sh && command -v setpriv && python3 -c "import psycopg2"
ENTRYPOINT ["/run-odoo.sh"]
CMD []
