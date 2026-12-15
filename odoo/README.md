# Odoo 19 Community (experimental)

Install from the ha-apps repository in Home Assistant. Start the app and open its Web UI on port 8069. The initial database master password is printed in the first startup log; keep it private. Create a database and administrator, then install Point of Sale and restaurant features as needed.

PostgreSQL uses a local Unix socket only. Database, filestore and custom addons persist under /data. The master password is stored in /data/master-password. Do not expose port 8069 directly to the Internet. Use a trusted network or authenticated VPN.

Stop the app before taking a backup to ensure database and filestore consistency. Restore testing is required before production use. This initial release is experimental, amd64 only, and does not include Enterprise, payment terminal integration, Ingress or SmartRestaurant integration.
