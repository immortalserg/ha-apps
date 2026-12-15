# Odoo 19 Community (experimental)

Install from the ha-apps repository in Home Assistant. Start the app and open its Web UI on port 8069. The initial database master password is printed in the first startup log; keep it private. Create a database and administrator, then install Point of Sale and restaurant features as needed.

PostgreSQL uses a local Unix socket only. Database, filestore and custom addons persist under /data. The master password is stored in /data/master-password. Do not expose port 8069 directly to the Internet. Use a trusted network or authenticated VPN.

Stop the app before taking a backup to ensure database and filestore consistency. Restore testing is required before production use. This initial release is experimental, amd64 only, and does not include Enterprise, payment terminal integration, Ingress or SmartRestaurant integration.

## External PostgreSQL

Set db_mode to external in the app configuration, then enter db_host (the PostgreSQL app's internal hostname or server IP), db_port, db_user, db_password and db_sslmode. The role needs LOGIN and CREATEDB for Odoo's database manager and access to the postgres maintenance database; do not grant superuser. Use require or certificate verification where supported. Internal PostgreSQL is not started in external mode. Switching modes does not migrate databases; migrate the database and matching filestore separately. Back up the external database separately from the HA app. Existing local data is retained.
