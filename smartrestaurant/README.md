# SmartRestaurant

Sets up [SmartRestaurant](https://github.com/immortalserg/smart-restaurant-odoo) in an Odoo 20 app from these settings. The app runs once and stops: start it again after changing the settings or the module code.

On each start it:

1. Optionally updates the modules from git into `/share` (`modules_repo`, `modules_branch`, `modules_path`).
2. If the SmartRestaurant module code changed since the last run (or on the first run), restarts the Odoo app (`odoo_app`) so Odoo loads the new Python code.
3. Logs in to Odoo with the administrator account through the Odoo web API.
4. Activates the `languages` (with interface translations).
5. Upgrades the installed SmartRestaurant modules when the code changed, then installs the `modules` that are missing (dependencies come along).
6. Configures LibreTranslate (`libretranslate_url`, `libretranslate_api_key`), runs the connection test and, with `translate_existing`, queues translations of existing names.
7. Creates the photo folder (`/share/smartrestaurant/photos` with `dishes`, `ingredients`, `categories`), sets it in Odoo and saves the pictures found there. Copy photos into it over Samba (`\\homeassistant\share\smartrestaurant\photos`); name each file like the dish, ingredient or category.

Odoo itself is not modified by this app. Settings written here replace the LibreTranslate settings made in Odoo.

## Settings

| Option | Meaning |
|---|---|
| `odoo_app` | Odoo app to restart after a code change and to find automatically, e.g. `odoo20_dev` or `odoo20`. Empty: never restart |
| `odoo_url` | Odoo address if it should not be found automatically, e.g. `http://192.168.1.10:8072` |
| `database`, `login`, `password` | Odoo database and an administrator account |
| `modules` | Modules to install. `smart_restaurant_translate` brings Base and KDS; `smart_restaurant_catalog` adds ingredients, recipes, import/export and photos (installs Manufacturing); `smart_restaurant_menu` adds the guest menu screen and menu API; `smart_restaurant_pos` adds dish modifiers in the POS (Without … / + …) built from recipes |
| `languages` | Odoo language codes: `ru_RU`, `fr_FR`, `de_DE`, `en_US` … |
| `libretranslate_url` | LibreTranslate as seen from Odoo, e.g. `http://192.168.1.10:5000` (not `localhost`) |
| `libretranslate_api_key` | Only if the LibreTranslate server requires a key |
| `translate_existing` | Queue translations of names created before |
| `modules_repo` | Git URL of the modules (default: the public `https://github.com/immortalserg/smart-restaurant-odoo`, no token needed). Empty: use what is already in `modules_path` |
| `modules_branch` | `20.0` (stable) or `develop` |
| `modules_path` | Folder in `/share` that the Odoo app reads: `/share/odoo20_dev/addons` (DEV) or `/share/odoo20/addons` |
| `github_token` | Only for a private repository: a token with read access |
| `wait_timeout` | Seconds to wait for Odoo to answer |
| `photos_folder` | Photo folder inside `/share` (empty: not used) |
| `photos_sync` | Save the pictures of the folder at every start |
| `photos_auto_sync_minutes` | Odoo checks the folder every N minutes (0: only by the button) |

An existing git clone in `modules_path` is fast-forwarded; a non-empty folder that is not a git clone is left alone and reported. The token is passed per command and not stored in the clone.

## Typical development loop

After setup the log shows `Menu screen: …` — the address to open in Fully Kiosk or a Home Assistant Webpage card.

Push code → start this app → it pulls, restarts Odoo, upgrades the modules. Check the log for `SmartRestaurant setup finished`.
