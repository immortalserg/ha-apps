# Xibo CMS for Home Assistant

**Experimental, not an official Xibo product.** This package runs the upstream Xibo CMS web application and XMR 1.5 together as a Home Assistant app. It does **not** run Docker Compose inside Home Assistant and **does not** provision MySQL, Memcached or QuickChart.

## Prerequisites

- A reachable **MySQL 8.4** server with an empty database and a dedicated account granted full permissions on it (or an existing Xibo database you have backed up).
- At least an **amd64 Home Assistant OS** machine with adequate free RAM/storage.
- An optional QuickChart service for report charts.

> For a complete standalone installation, the officially supported Docker Compose distribution is the recommended option: https://github.com/xibosignage/xibo-cms#installation

## Install

1. Add `https://github.com/immortalserg/ha-apps` as a Home Assistant app repository.
2. Install **Xibo CMS** from the app store after its container image is published.
3. In the app configuration, set `mysql_host`, `mysql_database`, `mysql_user`, `mysql_password`. Use resolvable hostnames or IPs reachable **from the Home Assistant app container**. Do not use `127.0.0.1` for another container/host.
4. Start the app and open `http://HOME_ASSISTANT_IP:8088`. Initial upstream credentials on a fresh instance are `xibo_admin` / `password`; **change them immediately**.
5. Configure the **public XMR address** in Xibo settings to point to a network address accessible from players, including its TCP port.

The bundled XMR uses localhost:8081 internally and publishes TCP 9505. The default mapped HTTP port is `8088`, adjustable from the Home Assistant app Network screen.

## Data and backups

The CMS library, custom files and backup directory live under the Home Assistant app's `/data/xibo` storage, surviving normal app upgrades. The **MySQL database lives outside this app** and must be included in an independent backup strategy; an app backup alone cannot restore the complete CMS.

The app does not bundle an SMTP relay; configure SMTP if you need email. Anonymous usage reporting is disabled by default.

## Limitations

- CMS and XMR are supervised together; an external MySQL-compatible database remains required. MariaDB 10.11, 11.4 and 11.8 passed integration smoke tests. WebSocket XMR access is not exposed.
- No Home Assistant ingress; use a trusted network, TLS reverse proxy, authentication and proper firewall rules for remote access.
- Xibo's upstream image is pinned to `2026.11.88`; upgrades require explicit rebuild and migration testing.
- Do not expose MySQL, internal XMR HTTP API or the unsecured CMS HTTP port to the public Internet.
- The upstream Docker entrypoint expects a writable CMS directory and an accessible database. See the upstream project for CMS troubleshooting and XMR details.

Source: https://github.com/xibosignage/xibo-cms (AGPL-3.0-or-later).

## Administrator credentials (0.2.1)
Set `admin_username` and `admin_password` (12–72 bytes) to replace the factory administrator credentials. Existing non-default credentials are preserved unless `admin_reset_credentials` is enabled. Reset targets built-in super administrator ID 1 only. After a successful reset, disable the switch and restart to rearm it for future use. Blank password with reset disabled leaves credentials unchanged. Back up the database before resetting.

## Browser player PWA (0.2.2)

The add-on now builds and hosts the third-party [xiboplayer PWA](https://github.com/xiboplayer/xiboplayer) at `http://HOME_ASSISTANT_IP:8088/player/pwa/` on the **same origin** as Xibo CMS. It is an AGPL-3.0-or-later component pinned to upstream commit `c36f27361c6b9abdc8fda54d0aecd0073f24df00`; its copyright and license remain upstream's. This is not an official Xibo Player.

To embed the PWA inside an HA Lovelace card, set `pwa_frame_origins` in the add-on options to the **origin** of the HA interface, e.g. `https://ha.example.org` or `http://192.168.1.20:8123` (space-separated for more than one origin). The generated frame-ancestors policy applies **only to the player** and defaults to same-origin. Use HTTPS for the player if your HA dashboard uses HTTPS; browsers block HTTPS→HTTP iframes. In Xibo Browser Player card use the PWA URL above. The first screen needs manual registration and authorization in CMS.

XMR WebSocket remains unavailable from outside the add-on; polling mode is expected. TV browsers may restrict third-party iframe storage and service workers. Test before production deployment.

### Experimental HTTP player (0.2.4)
On trusted isolated LANs the bundled player can generate XMR RSA keys using node-forge when Web Crypto SubtleCrypto is unavailable. HTTPS still uses native Web Crypto. No browser flags are required for key generation. Service Worker and other secure-context APIs remain unavailable on HTTP; full playback without them is not yet verified. HTTP does not protect credentials or media in transit. The AGPL player modification is in `patch-player-http.py`, applied to the pinned upstream revision in the Dockerfile.
