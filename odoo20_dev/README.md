# Odoo 20 DEV

Separate Odoo 20 test instance on port **8072**, next to the Odoo 19 apps. Configure any PostgreSQL login managed externally. Use a dedicated role (default `odoo20_dev`) and database, not production credentials. Database names must be `o20dev` or `o20dev_*`; this keeps them apart from Odoo 19 (`odoo*`, `odoo_dev*`) and Odoo 20 production (`o20_*`) databases. Existing initialized Odoo databases are used without changing credentials; empty databases are initialized; missing databases are created if the role has CREATEDB. Existing nonempty unrelated or partially initialized databases are rejected. Set admin_login and admin_password for initialization. Master password is internal and the database manager is disabled. If initialization fails after base installation, the pending marker blocks startup; inspect logs and recover manually. Existing Odoo databases require matching filestore for attachments. Odoo 19 databases cannot be used.

## Modules under development

Modules are loaded from `/share/odoo20_dev/addons` when this folder exists (mounted read-only). In the Terminal & SSH app:

```sh
mkdir -p /share/odoo20_dev
git clone https://github.com/immortalserg/smart-restaurant-odoo /share/odoo20_dev/addons
```

For a private repository git asks for your GitHub user name and a personal access token. Then:

1. Restart this app and check the log for `Extra addons from /share/odoo20_dev/addons`.
2. Log in, enable developer mode (Settings → Activate developer mode), then Apps → Update Apps List.
3. Remove the "Apps" search filter, find the module and press Install.

To test changes: `cd /share/odoo20_dev/addons && git pull`, restart the app and press Upgrade on the module. New fields, views and access rights are applied only by Upgrade.
