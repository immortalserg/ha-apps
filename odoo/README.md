# Odoo 19 Community (experimental)

Install from ha-apps in Home Assistant. An external PostgreSQL server is required (CI targets PostgreSQL 16 and 17). Configure db_host, db_port, db_user, db_password and db_sslmode before starting. The role needs LOGIN and CREATEDB and access to the postgres maintenance database; a dedicated non-superuser role is recommended.

Open the Web UI on port 8069. The initial database master password is printed in the first startup log; keep it private. Create a database and administrator, then install Point of Sale and restaurant features as needed.

## Database manager

Set master_password to a strong secret in the app configuration, or leave it empty to retain the stored password (generated on first startup). A nonempty setting overrides the stored password at each restart. The default db_filter is ^odoo.*$; name databases accordingly or adjust the filter to match an existing Odoo database. Set list_db to false after provisioning to disable the database manager. The filter is not a PostgreSQL permission boundary; use a dedicated database role and restrict database privileges. Never manage unrelated databases using Odoo.

Filestore and custom addons persist under /data. The master password is stored in /data/master-password. Back up the external database separately and coordinate backups with the filestore while Odoo is stopped. Existing embedded database files from older versions are not deleted or migrated. Do not expose port 8069 directly to the Internet. Use a trusted network or authenticated VPN.

This release is experimental, amd64 only, and does not include Enterprise, payment terminal integration, Ingress or SmartRestaurant integration.
