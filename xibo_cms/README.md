# Xibo CMS for Home Assistant

**Experimental, not an official Xibo product.** This package runs only the upstream Xibo CMS web application as a Home Assistant app. It does **not** run Docker Compose inside Home Assistant and **does not** provision MySQL, XMR, Memcached or QuickChart.

## Prerequisites

- A reachable **MySQL 8.4** server with an empty database and a dedicated account granted full permissions on it (or an existing Xibo database you have backed up).
- An independently running **Xibo XMR** message router (upstream image `ghcr.io/xibosignage/xibo-xmr:1.5`). Its HTTP API must be reachable by the CMS, and players must reach its public TCP port (typically `9505`).
- At least an **amd64 Home Assistant OS** machine with adequate free RAM/storage.
- An optional QuickChart service for report charts.

> For a complete standalone installation, the officially supported Docker Compose distribution is the recommended option: https://github.com/xibosignage/xibo-cms#installation

## Install

1. Add `https://github.com/immortalserg/ha-apps` as a Home Assistant app repository.
2. Install **Xibo CMS** from the app store after its container image is published.
3. In the app configuration, set `mysql_host`, `mysql_database`, `mysql_user`, `mysql_password` and `xmr_host`. Use resolvable hostnames or IPs reachable **from the Home Assistant app container**. Do not use `127.0.0.1` for another container/host.
4. Start the app and open `http://HOME_ASSISTANT_IP:8088`. Initial upstream credentials on a fresh instance are `xibo_admin` / `password`; **change them immediately**.
5. Configure the **public XMR address** in Xibo settings to point to a network address accessible from players, including its TCP port.

The default mapped HTTP port is `8088`, adjustable from the Home Assistant app Network screen.

## Data and backups

The CMS library, custom files and backup directory live under the Home Assistant app's `/data/xibo` storage, surviving normal app upgrades. The **MySQL database lives outside this app** and must be included in an independent backup strategy; an app backup alone cannot restore the complete CMS.

The app does not bundle an SMTP relay; configure SMTP if you need email. Anonymous usage reporting is disabled by default.

## Limitations

- This is a **single-service CMS wrapper**, not the complete Xibo stack; XMR service is mandatory for normal player messaging.
- No Home Assistant ingress; use a trusted network, TLS reverse proxy, authentication and proper firewall rules for remote access.
- Xibo's upstream image is pinned to `2026.11.88`; upgrades require explicit rebuild and migration testing.
- Do not expose MySQL, internal XMR HTTP API or the unsecured CMS HTTP port to the public Internet.
- The upstream Docker entrypoint expects a writable CMS directory and an accessible database. See the upstream project for CMS troubleshooting and XMR deployment details.

Source: https://github.com/xibosignage/xibo-cms (AGPL-3.0-or-later).
