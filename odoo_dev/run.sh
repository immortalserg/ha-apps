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
if user != 'odoo_dev':
    raise SystemExit('DEV requires a dedicated PostgreSQL role named odoo_dev')
master = o.get('master_password') or ''
dbfilter = o.get('db_filter', '^odoo_dev(_.*)?)
if any(c in v for v in (master, dbfilter) for c in ('\n','\r','\x00')):
    raise SystemExit('Invalid master password or database filter')
if dbfilter != '^odoo_dev(_.*)?
except re.error:
    raise SystemExit('Invalid database filter regular expression')
secret = Path('/data/master-password')
if master:
    secret.write_text(master)
elif secret.exists() and secret.stat().st_size:
    master = secret.read_text().rstrip('\n')
else:
    master = secrets.token_urlsafe(32)
    secret.write_text(master)
    print('Initial database master password: ' + master, flush=True)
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
cfg = configparser.ConfigParser(interpolation=None)
cfg.read('/run/odoo-ha.conf')
cfg['options'] = dict(admin_passwd=master, data_dir='/data/odoo',
    addons_path='/usr/lib/python3/dist-packages/odoo/addons,/opt/smartrestaurant-addons,/data/custom-addons',
    http_interface='0.0.0.0', http_port='8069', dbfilter=dbfilter,
    list_db=str(o.get('list_db', True)))
cfg['options'].update(db_host=host, db_port=str(port), db_user=user, db_password=password, db_sslmode=sslmode)
with open('/run/odoo-ha.conf','w') as f:
    cfg.write(f)
PY
chown odoo:odoo /run/odoo-ha.conf
exec setpriv --reuid=odoo --regid=odoo --init-groups odoo -c /run/odoo-ha.conf
)
if any(c in v for v in (master, dbfilter) for c in ('\n','\r','\x00')):
    raise SystemExit('Invalid master password or database filter')
try:
    re.compile(dbfilter)
except re.error:
    raise SystemExit('Invalid database filter regular expression')
secret = Path('/data/master-password')
if master:
    secret.write_text(master)
elif secret.exists() and secret.stat().st_size:
    master = secret.read_text().rstrip('\n')
else:
    master = secrets.token_urlsafe(32)
    secret.write_text(master)
    print('Initial database master password: ' + master, flush=True)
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
cfg = configparser.ConfigParser(interpolation=None)
cfg.read('/run/odoo-ha.conf')
cfg['options'] = dict(admin_passwd=master, data_dir='/data/odoo',
    addons_path='/usr/lib/python3/dist-packages/odoo/addons,/opt/smartrestaurant-addons,/data/custom-addons',
    http_interface='0.0.0.0', http_port='8069', dbfilter=dbfilter,
    list_db=str(o.get('list_db', True)))
cfg['options'].update(db_host=host, db_port=str(port), db_user=user, db_password=password, db_sslmode=sslmode)
with open('/run/odoo-ha.conf','w') as f:
    cfg.write(f)
PY
chown odoo:odoo /run/odoo-ha.conf
exec setpriv --reuid=odoo --regid=odoo --init-groups odoo -c /run/odoo-ha.conf
:
    raise SystemExit('DEV database filter must remain restricted to odoo_dev')
try:
    re.compile(dbfilter)
except re.error:
    raise SystemExit('Invalid database filter regular expression')
secret = Path('/data/master-password')
if master:
    secret.write_text(master)
elif secret.exists() and secret.stat().st_size:
    master = secret.read_text().rstrip('\n')
else:
    master = secrets.token_urlsafe(32)
    secret.write_text(master)
    print('Initial database master password: ' + master, flush=True)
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
cfg = configparser.ConfigParser(interpolation=None)
cfg.read('/run/odoo-ha.conf')
cfg['options'] = dict(admin_passwd=master, data_dir='/data/odoo',
    addons_path='/usr/lib/python3/dist-packages/odoo/addons,/opt/smartrestaurant-addons,/data/custom-addons',
    http_interface='0.0.0.0', http_port='8069', dbfilter=dbfilter,
    list_db=str(o.get('list_db', True)))
cfg['options'].update(db_host=host, db_port=str(port), db_user=user, db_password=password, db_sslmode=sslmode)
with open('/run/odoo-ha.conf','w') as f:
    cfg.write(f)
PY
chown odoo:odoo /run/odoo-ha.conf
exec setpriv --reuid=odoo --regid=odoo --init-groups odoo -c /run/odoo-ha.conf
)
if any(c in v for v in (master, dbfilter) for c in ('\n','\r','\x00')):
    raise SystemExit('Invalid master password or database filter')
try:
    re.compile(dbfilter)
except re.error:
    raise SystemExit('Invalid database filter regular expression')
secret = Path('/data/master-password')
if master:
    secret.write_text(master)
elif secret.exists() and secret.stat().st_size:
    master = secret.read_text().rstrip('\n')
else:
    master = secrets.token_urlsafe(32)
    secret.write_text(master)
    print('Initial database master password: ' + master, flush=True)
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
cfg = configparser.ConfigParser(interpolation=None)
cfg.read('/run/odoo-ha.conf')
cfg['options'] = dict(admin_passwd=master, data_dir='/data/odoo',
    addons_path='/usr/lib/python3/dist-packages/odoo/addons,/opt/smartrestaurant-addons,/data/custom-addons',
    http_interface='0.0.0.0', http_port='8069', dbfilter=dbfilter,
    list_db=str(o.get('list_db', True)))
cfg['options'].update(db_host=host, db_port=str(port), db_user=user, db_password=password, db_sslmode=sslmode)
with open('/run/odoo-ha.conf','w') as f:
    cfg.write(f)
PY
chown odoo:odoo /run/odoo-ha.conf
exec setpriv --reuid=odoo --regid=odoo --init-groups odoo -c /run/odoo-ha.conf
