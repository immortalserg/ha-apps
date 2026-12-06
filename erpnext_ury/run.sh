#!/usr/bin/env bash
set -euo pipefail
cd /home/frappe/frappe-bench
umask 077
mkdir -p /data/sites /data/logs
cachepid=""
queuepid=""
cleanup() { for pid in "$cachepid" "$queuepid"; do if [ -n "$pid" ]; then kill "$pid" 2>/dev/null || true; wait "$pid" || true; fi; done; }
trap cleanup EXIT
if [ "$(jq -r '.redis_external' /data/options.json)" = true ]; then
  cache_url=$(python -c 'import json,urllib.parse as u; c=json.load(open("/data/options.json")); print("redis://"+(":"+u.quote(c["redis_password"],safe="")+"@" if c["redis_password"] else "")+c["redis_host"]+":"+str(c["redis_port"])+"/"+str(c["redis_cache_db"]))')
  queue_url=$(python -c 'import json,urllib.parse as u; c=json.load(open("/data/options.json")); print("redis://"+(":"+u.quote(c["redis_password"],safe="")+"@" if c["redis_password"] else "")+c["redis_host"]+":"+str(c["redis_port"])+"/"+str(c["redis_queue_db"]))')
  /home/frappe/frappe-bench/env/bin/python -c 'import redis,sys; [redis.Redis.from_url(x).ping() for x in sys.argv[1:]]' "$cache_url" "$queue_url"
else
  redis-server --bind 127.0.0.1 --port 13000 --save "" --appendonly no &
  cachepid=$!
  redis-server --bind 127.0.0.1 --port 11000 --save "" --appendonly no &
  queuepid=$!
  cache_url=redis://127.0.0.1:13000
  queue_url=redis://127.0.0.1:11000
fi
dbhost=$(jq -er '.mysql_host | select(length>0)' /data/options.json)
dbport=$(jq -er '.mysql_port' /data/options.json)
dbuser=$(jq -er '.mysql_user | select(length>0)' /data/options.json)
dbpass=$(jq -er '.mysql_password | select(length>0)' /data/options.json)
dbname=$(jq -er '.mysql_database | select(length>0)' /data/options.json)
if [ "$dbname" != "$dbuser" ]; then echo "Frappe v15 requires matching database and username"; exit 1; fi
for i in $(seq 1 90); do
  MYSQL_PWD="$dbpass" mariadb -h "$dbhost" -P "$dbport" -u "$dbuser" -D "$dbname" -e 'SELECT 1' >/dev/null 2>&1 && break
  sleep 1
done
MYSQL_PWD="$dbpass" mariadb -h "$dbhost" -P "$dbport" -u "$dbuser" -D "$dbname" -e 'SELECT 1' >/dev/null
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
gosu frappe bench set-config -g redis_cache "$cache_url"
gosu frappe bench set-config -g redis_queue "$queue_url"
gosu frappe bench set-config -g redis_socketio "$queue_url"
gosu frappe bench set-config -g -p socketio_port 9000
tables=$(MYSQL_PWD="$dbpass" mariadb -h "$dbhost" -P "$dbport" -u "$dbuser" -D "$dbname" -Nse 'SHOW TABLES')
if [ -z "$tables" ]; then
  if [ -d sites/restaurant.local ]; then
    mv sites/restaurant.local "sites/restaurant.local.failed.$(date +%s)"
  fi
  admin=$(jq -r '.admin_password // ""' /data/options.json)
  if [ "${#admin}" -lt 12 ]; then echo "Set admin_password (at least 12 characters) in HA options before starting."; exit 1; fi
  gosu frappe bench new-site restaurant.local --no-setup-db --db-type mariadb --db-name "$dbname" --db-password "$dbpass" --db-host "$dbhost" --db-port "$dbport" --admin-password "$admin"
elif [ ! -f sites/restaurant.local/site_config.json ] || [ "$(jq -r '.db_name' sites/restaurant.local/site_config.json)" != "$dbname" ]; then
  echo "Nonempty database with missing or mismatched site configuration; refusing to overwrite."
  exit 1
fi
for app in erpnext hrms ury; do
  if ! gosu frappe bench --site restaurant.local list-apps --format json | python -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if sys.argv[1] in d else 1)' "$app"; then
    gosu frappe bench --site restaurant.local install-app "$app"
  fi
done
gosu frappe bench --site restaurant.local migrate
gosu frappe bench use restaurant.local
gosu frappe bench --site restaurant.local enable-scheduler
# Run nginx workers as the site owner so new public files with mode 0600 remain readable.
# Only the explicit public files alias is exposed; private files remain behind Frappe.
sed -i -E 's/^user[[:space:]]+[^;]+;/user frappe;/' /etc/nginx/nginx.conf
nginx -t
cleanup
if [ "$(jq -r '.redis_external' /data/options.json)" = true ]; then
  sed '/^\[program:cache\]/,/^\[program:web\]/{ /^\[program:web\]/!d; }' /etc/supervisor/restaurant.conf > /tmp/restaurant.conf
else
  cp /etc/supervisor/restaurant.conf /tmp/restaurant.conf
fi
trap - EXIT
exec supervisord -n -c /tmp/restaurant.conf
