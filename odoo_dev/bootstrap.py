import json
import sys
import psycopg2
from odoo.tools import config

o = json.load(sys.stdin)
name = o.get('database_name', 'odoo_dev')
config.parse_config(['-c', '/run/odoo-ha.conf'])
from odoo.service import db

with psycopg2.connect(host=o['db_host'], port=o.get('db_port', 5432),
                      user=o['db_user'], password=o['db_password'],
                      sslmode=o.get('db_sslmode', 'prefer'), dbname='postgres') as conn:
    with conn.cursor() as cur:
        cur.execute('SELECT 1 FROM pg_database WHERE datname = %s', (name,))
        exists = cur.fetchone() is not None
if exists:
    print('DEV database already exists; administrator credentials unchanged', flush=True)
else:
    login = o.get('admin_login', '').strip()
    password = o.get('admin_password', '')
    if not login or len(password) < 8:
        raise SystemExit('Set admin_login and admin_password (at least 8 characters)')
    print('Creating DEV database and administrator', flush=True)
    db.exp_create_database(name, False, o.get('language', 'en_US'), password, login, o.get('country', 'LU'))
    print('DEV database creation finished', flush=True)
