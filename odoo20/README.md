# Odoo 20 Community (experimental)

Separate Odoo 20 instance that runs next to the Odoo 19 app. Install from ha-apps in Home Assistant. An external PostgreSQL server is required (CI targets PostgreSQL 16 and 17). Configure db_host, db_port, db_user, db_password and db_sslmode before starting. The role needs LOGIN and CREATEDB and access to the postgres maintenance database; use a dedicated non-superuser role (default `odoo20`), not the role of the Odoo 19 app.

Open the Web UI on port **8071**. The initial database master password is printed in the first startup log; keep it private. Create a database whose name starts with `o20_` (for example `o20_restaurant`), then install Point of Sale and restaurant features as needed.

## Separation from Odoo 19

Odoo 19 cannot open an Odoo 20 database and Community has no built-in migration. The default db_filter `^o20_.*$` does not match the Odoo 19 app's databases (`odoo*`) and vice versa, so both apps can share one PostgreSQL server. Keep the prefixes distinct if you change the filters.

## Additional modules

Modules are loaded from `/share/odoo20/addons` when this folder exists (mounted read-only). Each module is a subfolder with `__manifest__.py`. For example, in the Terminal & SSH app:

```sh
mkdir -p /share/odoo20
git clone https://github.com/immortalserg/smart-restaurant-odoo /share/odoo20/addons
```

Files must be readable by all users (default for git clone). Restart the app, enable developer mode, use Apps → Update Apps List and install the module. After `git pull`, restart the app and press Upgrade on the changed module. Modules in this folder must target Odoo 20.

## Database manager

Set master_password to a strong secret in the app configuration, or leave it empty to retain the stored password (generated on first startup). A nonempty setting overrides the stored password at each restart. Set list_db to false after provisioning to disable the database manager. The filter is not a PostgreSQL permission boundary; use a dedicated database role and restrict database privileges. Never manage unrelated databases using Odoo.

Filestore and custom addons persist under /data. The master password is stored in /data/master-password. Back up the external database separately and coordinate backups with the filestore while Odoo is stopped. Do not expose port 8071 directly to the Internet. Use a trusted network or authenticated VPN.

This release is experimental, amd64 only, and does not include Enterprise, payment terminal integration or Ingress.
