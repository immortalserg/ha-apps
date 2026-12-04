#!/usr/bin/env bash
set -euo pipefail
cd /home/frappe/frappe-bench
umask 077
mkdir -p /data/mysql /data/sites /data/logs /run/mysqld
chown mysql:mysql /data/mysql /run/mysqld
if [ ! -d /data/mysql/mysql ]; then
  mariadb-install-db --user=mysql --datadir=/data/mysql --auth-root-authentication-method=socket
fi
mariadbd --user=mysql --datadir=/data/mysql --bind-address=127.0.0.1 --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci &
dbpid=$!
redis-server --bind 127.0.0.1 --port 13000 --save "" --appendonly no &
cachepid=$!
redis-server --bind 127.0.0.1 --port 11000 --save "" --appendonly no &
queuepid=$!
trap 'kill "$dbpid" "$cachepid" "$queuepid" 2>/dev/null || true' EXIT
for i in $(seq 1 90); do mariadb-admin ping --silent && break; sleep 1; done
mariadb-admin ping --silent
if [ ! -f /data/db-password ]; then
  python -c 'import secrets; print(secrets.token_hex(32))' > /data/db-password
fi
dbpass=$(cat /data/db-password)
mariadb -e "CREATE USER IF NOT EXISTS 'frappe_setup'@'localhost' IDENTIFIED BY '$dbpass'; GRANT ALL PRIVILEGES ON *.* TO 'frappe_setup'@'localhost' WITH GRANT OPTION;"
if [ ! -f /data/sites/apps.txt ]; then cp sites/apps.txt /data/sites/; fi
cp sites/apps.txt /data/sites/apps.txt
if [ -d sites ] && [ ! -L sites ]; then
  rm -rf /data/sites/assets
  cp -a sites/assets /data/sites/assets
  rm -rf sites
  ln -s /data/sites sites
fi
chown -R frappe:frappe /data/sites /data/logs
gosu frappe bench set-config -g db_host 127.0.0.1
gosu frappe bench set-config -g redis_cache redis://127.0.0.1:13000
gosu frappe bench set-config -g redis_queue redis://127.0.0.1:11000
gosu frappe bench set-config -g redis_socketio redis://127.0.0.1:11000
gosu frappe bench set-config -g -p socketio_port 9000
if [ ! -f sites/restaurant.local/site_config.json ]; then
  admin=$(jq -r '.admin_password // ""' /data/options.json)
  if [ "${#admin}" -lt 12 ]; then echo "Set admin_password (at least 12 characters) in HA options before starting."; exit 1; fi
  gosu frappe bench new-site restaurant.local --db-root-username frappe_setup --db-root-password "$dbpass" --admin-password "$admin" --mariadb-user-host-login-scope localhost
fi
for app in erpnext hrms ury; do
  if ! gosu frappe bench --site restaurant.local list-apps --format json | python -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if sys.argv[1] in d else 1)' "$app"; then
    gosu frappe bench --site restaurant.local install-app "$app"
  fi
done
gosu frappe bench --site restaurant.local migrate
gosu frappe bench use restaurant.local
gosu frappe bench --site restaurant.local enable-scheduler
kill "$dbpid" "$cachepid" "$queuepid"
wait "$dbpid" || true
wait "$cachepid" || true
wait "$queuepid" || true
trap - EXIT
exec supervisord -n -c /etc/supervisor/restaurant.conf
