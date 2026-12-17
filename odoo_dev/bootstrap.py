import json
import sys
import subprocess
from pathlib import Path
import psycopg2
from psycopg2 import sql
from odoo.tools import config

o = json.load(sys.stdin)
name = o.get('database_name', 'odoo_dev')
config.parse_config(['-c', '/run/odoo-ha.conf'])
params = dict(host=o['db_host'], port=o.get('db_port', 5432),
              user=o['db_user'], password=o['db_password'],
              sslmode=o.get('db_sslmode', 'prefer'))
with psycopg2.connect(**params, dbname='postgres') as conn:
    with conn.cursor() as cur:
        cur.execute('SELECT 1 FROM pg_database WHERE datname = %s', (name,))
        exists = cur.fetchone() is not None
pending = Path('/data/odoo/.bootstrap-' + name)
if exists:
    with psycopg2.connect(**params, dbname=name) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.ir_module_module'), to_regclass('public.res_users')")
            modules, users = cur.fetchone()
            if modules and users:
                cur.execute("SELECT state FROM ir_module_module WHERE name = 'base'")
                if cur.fetchone() == ('installed',) and not pending.exists():
                    print('Existing Odoo database: administrator unchanged', flush=True)
                    sys.exit(0)
            cur.execute("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_%' AND c.relkind IN ('r','p','v','m','f','S')")
            if cur.fetchone()[0]:
                raise SystemExit('Database is not empty or Odoo initialization is incomplete; refusing to overwrite')
login = o.get('admin_login', '').strip()
password = o.get('admin_password', '')
if not login or len(password) < 8:
    raise SystemExit('Set admin_login and admin_password (at least 8 characters)')
if not exists:
    conn = psycopg2.connect(**params, dbname='postgres')
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql.SQL('CREATE DATABASE {} TEMPLATE template0 ENCODING \'UTF8\'').format(sql.Identifier(name)))
    finally:
        conn.close()
pending.touch()
print('Initializing empty DEV database', flush=True)
subprocess.run(['odoo','-c','/run/odoo-ha.conf','-d',name,'-i','base','--without-demo=all','--stop-after-init','--no-http','--load-language='+o.get('language','en_US')], check=True)
script = "admin = env.ref('base.user_admin')\nadmin.write(" + repr({'login': login, 'password': password, 'lang': o.get('language','en_US')}) + ")\ncountry = env['res.country'].search([('code','='," + repr(o.get('country','LU')) + ")], limit=1)\nif country: admin.company_id.country_id = country\nenv.cr.commit()\n"
subprocess.run(['odoo','shell','-c','/run/odoo-ha.conf','-d',name,'--no-http'], input=script, text=True, check=True)
pending.unlink()
print('DEV database initialization finished', flush=True)
