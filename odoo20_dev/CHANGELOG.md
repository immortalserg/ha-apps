# Changelog

## 0.1.0-dev.2

- Only the configured `database_name` is exposed. Previously every `o20dev*` database matched, so a second one (for example a fresh `o20dev_1` next to an old `o20dev`) sent the browser to the database selector.

## 0.1.0-dev.1

- Odoo 20 Community DEV app next to the Odoo 19 DEV app, port 8072.
- Database names `o20dev` / `o20dev_*`; first-start database and administrator provisioning as in the Odoo 19 DEV app.
- Optional read-only modules folder `/share/odoo20_dev/addons` for module development.
