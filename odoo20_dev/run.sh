#!/bin/bash
set -Eeuo pipefail
umask 077
install -d -o odoo -g odoo -m 700 /data/odoo /data/custom-addons
echo "Using external PostgreSQL"
python3 - <<'PY'
import json
import configparser
import time
import secrets
import re
from pathlib import Path
import psycopg2
o = json.load(open('/data/options.json'))
host, user, password = (o.get(k, '') for k in ('db_host','db_user','db_password'))
port = int(o.get('db_port', 5432))
sslmode = o.get('db_sslmode', 'prefer')
if not all((host, user, password)) or any(c in v for v in (host,user,password) for c in ('\n','\r','\x00')) or not 1 <= port <= 65535:
    raise SystemExit('Invalid external PostgreSQL settings')
master = ''
name = o.get('database_name', 'o20dev')
if not re.fullmatch(r'o20dev(?:_[a-z0-9_]+)?', name):
    raise SystemExit('Invalid DEV database name')
# Expose exactly the configured database: other o20dev* databases on the same server
# would otherwise send the browser to the database selector.
dbfilter = '^' + re.escape(name) + '$'
if any(c in v for v in (master, dbfilter) for c in ('\n','\r','\x00')):
    raise SystemExit('Invalid master password or database filter')
try:
    re.compile(dbfilter)
except re.error:
    raise SystemExit('Invalid database filter regular expression')
secret = Path('/data/master-password')
if secret.exists() and secret.stat().st_size:
    master = secret.read_text().rstrip('\n')
else:
    master = secrets.token_urlsafe(32)
    secret.write_text(master)
secret.chmod(0o600)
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
addons = ['/usr/lib/python3/dist-packages/odoo/addons', '/data/custom-addons']
share_addons = Path('/share/odoo20_dev/addons')
if share_addons.is_dir():
    addons.append(str(share_addons))
    print('Extra addons from ' + str(share_addons), flush=True)
else:
    print('Optional addons folder ' + str(share_addons) + ' not found; create it in /share to add modules', flush=True)
cfg = configparser.ConfigParser(interpolation=None)
cfg.read('/run/odoo-ha.conf')
cfg['options'] = dict(admin_passwd=master, data_dir='/data/odoo',
    addons_path=','.join(addons),
    http_interface='0.0.0.0', http_port='8069', dbfilter=dbfilter,
    db_name=name, list_db='False')
cfg['options'].update(db_host=host, db_port=str(port), db_user=user, db_password=password, db_sslmode=sslmode)
with open('/run/odoo-ha.conf','w') as f:
    cfg.write(f)
PY
chown odoo:odoo /run/odoo-ha.conf
setpriv --reuid=odoo --regid=odoo --init-groups python3 /bootstrap-odoo.py < /data/options.json
exec setpriv --reuid=odoo --regid=odoo --init-groups odoo -c /run/odoo-ha.conf
