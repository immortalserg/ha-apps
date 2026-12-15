#!/bin/bash
set -Eeuo pipefail
umask 077
PG_BIN="$(find /usr/lib/postgresql -name initdb -printf '%h\n' | sort -V | tail -1)"
test -n "$PG_BIN"
install -d -o postgres -g postgres -m 700 /data/postgresql
install -d -o postgres -g postgres -m 755 /run/postgresql
install -d -o odoo -g odoo -m 700 /data/odoo /data/custom-addons
if [ ! -s /data/postgresql/PG_VERSION ]; then
  gosu postgres "$PG_BIN/initdb" -D /data/postgresql --auth-local=peer --auth-host=scram-sha-256
fi
gosu postgres "$PG_BIN/pg_ctl" -D /data/postgresql -o "-c listen_addresses='' -c unix_socket_directories=/run/postgresql" -w start
cleanup() { gosu postgres "$PG_BIN/pg_ctl" -D /data/postgresql -m fast -w stop || true; }
trap cleanup EXIT
if ! gosu postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='odoo'" | grep -qx 1; then
  gosu postgres createuser --createdb --no-superuser --no-createrole odoo
fi
if [ ! -s /data/master-password ]; then
  python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > /data/master-password
  echo "Initial database master password: $(cat /data/master-password)"
fi
cat > /run/odoo-ha.conf <<EOF
[options]
admin_passwd = $(cat /data/master-password)
db_host = False
db_user = odoo
data_dir = /data/odoo
addons_path = /usr/lib/python3/dist-packages/odoo/addons,/data/custom-addons
http_interface = 0.0.0.0
http_port = 8069
EOF
chown odoo:odoo /run/odoo-ha.conf
gosu odoo odoo -c /run/odoo-ha.conf &
pid=$!
trap 'kill -TERM "$pid" 2>/dev/null || true; wait "$pid" || true; exit 0' TERM INT
wait "$pid"
