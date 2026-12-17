# Odoo Community (DEV)

Separate HA app, port 8070, manual startup, independent /data and master password. Use a dedicated PostgreSQL instance if possible. Otherwise create a non-superuser role odoo_dev with LOGIN CREATEDB, no membership in production roles, and no access to production databases. Restrict production database CONNECT privileges explicitly; database filters alone are not security boundaries. Use database name odoo_dev or odoo_dev_test. Never use production credentials or data. Develop here first, then promote tested code to odoo/ with a version bump. Production app remains unchanged.

Set database_name, admin_login, admin_password, language and country before first start. The database is created on first start if absent; existing databases are never reset. The database manager is disabled. PostgreSQL role must already exist.
