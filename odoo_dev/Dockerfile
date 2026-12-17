FROM odoo:19.0
USER root
COPY addons /opt/smartrestaurant-addons
COPY bootstrap.py /bootstrap-odoo.py
COPY run.sh /run-odoo.sh
RUN python3 -m py_compile /bootstrap-odoo.py && chmod 755 /run-odoo.sh && command -v setpriv && python3 -c "import psycopg2"
ENTRYPOINT ["/run-odoo.sh"]
CMD []
