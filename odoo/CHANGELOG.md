# Changelog

## 0.1.6

- Repair startup script and CI syntax.
- Bundle initial SmartRestaurant core addon; preserve persistent custom addons.
- Add core installation smoke test.

## 0.1.5

- Configure master password, database name filter and database manager visibility from HA.
- Preserve the existing generated master password when no override is supplied.

## 0.1.4

- External PostgreSQL only; remove embedded server and all additional APT dependencies.
- Preserve existing data directories; no automatic database migration or deletion.
- Test external PostgreSQL 16 and 17.

## 0.1.3

- Restore the signed PostgreSQL PGDG repository to match the upstream Odoo image client packages and install PostgreSQL 16 without mixing incompatible common packages.

## 0.1.2

- Explicit PostgreSQL server dependencies and external PostgreSQL 16/17 CI smoke tests.

## 0.1.1

- Add optional external PostgreSQL connection with configurable TLS and startup retry.

## 0.1.0

- Initial experimental Odoo 19 Community app with local PostgreSQL.
