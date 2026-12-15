#!/bin/bash
set -Eeuo pipefail
umask 077
install -d -o odoo -g odoo -m 700 /data/odoo /data/custom-addons
cleanup() { :; }
mode="$(python3 -c 'import json,os; print(json.load(open("/data/options.json")).get("db_mode","internal") if os.path.exists("/data/options.json") else "internal")')"
case "$mode" in
internal)
PG_BIN="$(find /usr/lib/postgresql -name initdb -printf '%h\n' | sort -V | tail -1)"
test -n "$PG_BIN"
install -d -o postgres -g postgres -m 700 /data/postgresql
install -d -o postgres -g postgres -m 755 /run/postgresql
if [ ! -s /data/postgresql/PG_VERSION ]; then
  gosu postgres "$PG_BIN/initdb" -D /data/postgresql --auth-local=peer --auth-host=scram-sha-256
fi
gosu postgres "$PG_BIN/pg_ctl" -D /data/postgresql -o "-c listen_addresses='' -c unix_socket_directories=/run/postgresql" -w start
cleanup() { gosu postgres "$PG_BIN/pg_ctl" -D /data/postgresql -m fast -w stop || true; }
trap cleanup EXIT
if ! gosu postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='odoo'" | grep -qx 1; then
  gosu postgres createuser --createdb --no-superuser --no-createrole odoo
fi
;;
external) echo "Using external PostgreSQL";;
*) echo "Invalid db_mode" >&2; exit 1;;
esac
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
if [ "$mode" = external ]; then
  python3 - <<'PY'
import json
import configparser
import time
import psycopg2
o = json.load(open('/data/options.json'))
host, user, password = (o.get(k, '') for k in ('db_host','db_user','db_password'))
port = int(o.get('db_port', 5432))
sslmode = o.get('db_sslmode', 'prefer')
if not all((host, user, password)) or any(c in v for v in (host,user,password) for c in ('\n','\r','\x00')) or not 1 <= port <= 65535:
    raise SystemExit('Invalid external PostgreSQL settings')
for attempt in range(30):
    try:
        with psycopg2.connect(host=host, port=port, user=user, password=password, dbname='postgres', sslmode=sslmode, connect_timeout=3) as conn:
            pass
        conn.close()
        break
    except psycopg2.OperationalError:
        if attempt == 29:
            raise SystemExit('External PostgreSQL unavailable; check host, credentials and TLS')
        time.sleep(2)
cfg = configparser.ConfigParser(interpolation=None)
cfg.read('/run/odoo-ha.conf')
cfg['options'].update(db_host=host, db_port=str(port), db_user=user, db_password=password, db_sslmode=sslmode)
with open('/run/odoo-ha.conf','w') as f:
    cfg.write(f)
PY
fi
chown odoo:odoo /run/odoo-ha.conf
gosu odoo odoo -c /run/odoo-ha.conf &
pid=$!
trap 'kill -TERM "$pid" 2>/dev/null || true; wait "$pid" || true; exit 0' TERM INT
wait "$pid"
