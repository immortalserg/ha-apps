# Changelog

## 0.1.7

- When Odoo answers with a server error while starting (for example a database that needs a module upgrade), the log says so instead of waiting silently.

## 0.1.6

- Installs `smart_restaurant_kds` (kitchen screen and kitchen tickets) by default.

## 0.1.5

- Installs `smart_restaurant_pos` (dish modifiers in the POS) by default.
- The modules repository is public: `modules_repo` defaults to it and `github_token` is no longer needed.

## 0.1.4

- Photo folder: creates `/share/smartrestaurant/photos` with `dishes`, `ingredients` and `categories`, sets it in Odoo, saves the pictures at start and turns on the automatic sync (options `photos_folder`, `photos_sync`, `photos_auto_sync_minutes`; 0 turns the automatic sync off).

## 0.1.3

- `smart_restaurant_menu` (guest menu screen, menu API) is installed by default.
- The log shows the menu screen address after setup.

## 0.1.2

- `smart_restaurant_catalog` (ingredients, recipes, import/export, photos) is installed by default.

## 0.1.1

- Restart the Odoo app after a fresh clone of the modules, even when the code is the same as before: Odoo may have started while the folder was missing.

## 0.1.0

- First version: one-shot setup of SmartRestaurant in an Odoo 20 app through the Odoo web API.
- Languages, module install and upgrade, LibreTranslate settings and connection test.
- Optional sync of the modules from git into `/share` and restart of the Odoo app when the code changed.
