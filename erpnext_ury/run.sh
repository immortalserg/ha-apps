#!/usr/bin/env bash
set -euo pipefail
cd /home/frappe/frappe-bench
umask 077
mkdir -p /data/sites /data/logs
redis-server --bind 127.0.0.1 --port 13000 --save "" --appendonly no &
cachepid=$!
redis-server --bind 127.0.0.1 --port 11000 --save "" --appendonly no &
queuepid=$!
trap 'kill "$cachepid" "$queuepid" 2>/dev/null || true' EXIT
dbhost=$(jq -er '.mysql_host | select(length>0)' /data/options.json)
dbport=$(jq -er '.mysql_port' /data/options.json)
dbuser=$(jq -er '.mysql_admin_user | select(length>0)' /data/options.json)
dbpass=$(jq -er '.mysql_admin_password | select(length>0)' /data/options.json)
for i in $(seq 1 90); do
  MYSQL_PWD="$dbpass" mariadb -h "$dbhost" -P "$dbport" -u "$dbuser" -e 'SELECT 1' >/dev/null 2>&1 && break
  sleep 1
done
MYSQL_PWD="$dbpass" mariadb -h "$dbhost" -P "$dbport" -u "$dbuser" -e 'SELECT 1' >/dev/null
if [ ! -f /data/sites/apps.txt ]; then cp sites/apps.txt /data/sites/; fi
if [ ! -L sites ]; then cp sites/apps.txt /data/sites/apps.txt; fi
if [ -d sites ] && [ ! -L sites ]; then
  if [ ! -f /data/sites/common_site_config.json ] && [ -f sites/common_site_config.json ]; then
    cp sites/common_site_config.json /data/sites/common_site_config.json
  fi
  rm -rf /data/sites/assets
  cp -a sites/assets /data/sites/assets
  rm -rf sites
  ln -s /data/sites sites
fi
if [ ! -f /data/sites/common_site_config.json ]; then
  printf '{}\n' > /data/sites/common_site_config.json
fi
chown -R frappe:frappe /data/sites /data/logs
chmod 755 /data/sites
chmod 600 /data/sites/common_site_config.json
export HOME=/home/frappe
gosu frappe bench set-config -g db_host "$dbhost"
gosu frappe bench set-config -g -p db_port "$dbport"
gosu frappe bench set-config -g redis_cache redis://127.0.0.1:13000
gosu frappe bench set-config -g redis_queue redis://127.0.0.1:11000
gosu frappe bench set-config -g redis_socketio redis://127.0.0.1:11000
gosu frappe bench set-config -g -p socketio_port 9000
if [ ! -f sites/restaurant.local/site_config.json ]; then
  admin=$(jq -r '.admin_password // ""' /data/options.json)
  if [ "${#admin}" -lt 12 ]; then echo "Set admin_password (at least 12 characters) in HA options before starting."; exit 1; fi
  gosu frappe bench new-site restaurant.local --db-root-username "$dbuser" --db-host "$dbhost" --db-port "$dbport" --db-root-password "$dbpass" --admin-password "$admin" --mariadb-user-host-login-scope "%"
fi
for app in erpnext hrms ury; do
  if ! gosu frappe bench --site restaurant.local list-apps --format json | python -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if sys.argv[1] in d else 1)' "$app"; then
    gosu frappe bench --site restaurant.local install-app "$app"
  fi
done
gosu frappe bench --site restaurant.local migrate
gosu frappe bench use restaurant.local
gosu frappe bench --site restaurant.local enable-scheduler
kill "$cachepid" "$queuepid"
wait "$cachepid" || true
wait "$queuepid" || true
trap - EXIT
exec supervisord -n -c /etc/supervisor/restaurant.conf
