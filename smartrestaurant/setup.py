#!/usr/bin/env python3
"""SmartRestaurant setup app for Home Assistant.

Runs once: optionally syncs the SmartRestaurant modules from git into /share,
restarts the Odoo app when the module code changed, then configures Odoo through
its web API (the same session API the Odoo web client uses): languages, module
install/upgrade and LibreTranslate settings.
"""

import base64
import hashlib
import http.cookiejar
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DATA = Path("/data")
OPTIONS = DATA / "options.json"
STATE = DATA / "state.json"
SUPERVISOR = "http://supervisor"

SR_PREFIX = "smart_restaurant_"
LANG_RE = re.compile(r"[a-z]{2,3}(_[A-Za-z0-9]+)?(@[a-z]+)?")
MODULE_RE = re.compile(r"[a-z0-9_]+")
REPO_RE = re.compile(r"https://[A-Za-z0-9.-]+(:\d+)?/[A-Za-z0-9._/-]+")
BRANCH_RE = re.compile(r"[A-Za-z0-9._/-]+")


def log(message):
    print(message, flush=True)


class SetupError(Exception):
    pass


# -- options -----------------------------------------------------------------------


def load_options(raw):
    o = {
        "odoo_app": str(raw.get("odoo_app") or "").strip(),
        "odoo_url": str(raw.get("odoo_url") or "").strip().rstrip("/"),
        "database": str(raw.get("database") or "").strip(),
        "login": str(raw.get("login") or "").strip(),
        "password": str(raw.get("password") or ""),
        "modules": [
            str(m).strip()
            for m in raw.get("modules", ["smart_restaurant_translate"]) or []
            if str(m).strip()
        ],
        "languages": [str(c).strip() for c in (raw.get("languages") or []) if str(c).strip()],
        "libretranslate_url": str(raw.get("libretranslate_url") or "").strip(),
        "libretranslate_api_key": str(raw.get("libretranslate_api_key") or ""),
        "translate_existing": bool(raw.get("translate_existing", False)),
        "modules_repo": str(raw.get("modules_repo") or "").strip(),
        "modules_branch": str(raw.get("modules_branch") or "20.0").strip(),
        "modules_path": str(raw.get("modules_path") or "/share/odoo20_dev/addons").strip(),
        "github_token": str(raw.get("github_token") or ""),
        "wait_timeout": int(raw.get("wait_timeout") or 300),
        "photos_folder": str(
            raw.get("photos_folder", "/share/smartrestaurant/photos") or ""
        ).strip().rstrip("/"),
        "photos_sync": bool(raw.get("photos_sync", True)),
        "photos_auto_sync_minutes": int(raw.get("photos_auto_sync_minutes", 10) or 0),
    }
    if not o["database"] or not o["login"] or not o["password"]:
        raise SetupError("Set database, login and password of an Odoo administrator")
    if not o["odoo_url"] and not o["odoo_app"]:
        raise SetupError("Set odoo_url, or odoo_app to find Odoo automatically")
    if o["odoo_url"] and not re.fullmatch(r"https?://[^\s/]+(/[^\s]*)?", o["odoo_url"]):
        raise SetupError("odoo_url must look like http://192.168.1.10:8072")
    bad = [m for m in o["modules"] if not MODULE_RE.fullmatch(m)]
    if bad:
        raise SetupError("Invalid module names: " + ", ".join(bad))
    bad = [c for c in o["languages"] if not LANG_RE.fullmatch(c)]
    if bad:
        raise SetupError("Invalid language codes (use ru_RU, fr_FR ...): " + ", ".join(bad))
    if o["libretranslate_url"] and not re.fullmatch(r"https?://\S+", o["libretranslate_url"]):
        raise SetupError("libretranslate_url must start with http:// or https://")
    if o["modules_repo"]:
        if not REPO_RE.fullmatch(o["modules_repo"]):
            raise SetupError("modules_repo must be an https git URL")
        if not BRANCH_RE.fullmatch(o["modules_branch"]) or o["modules_branch"].startswith("-"):
            raise SetupError("Invalid modules_branch")
    path = Path(o["modules_path"])
    if not path.is_absolute() or not str(path).startswith("/share/") or ".." in path.parts:
        raise SetupError("modules_path must be a folder inside /share")
    if not 30 <= o["wait_timeout"] <= 3600:
        raise SetupError("wait_timeout must be between 30 and 3600 seconds")
    photos = Path(o["photos_folder"] or "/share/x")
    if not str(photos).startswith("/share/") or ".." in photos.parts:
        raise SetupError("photos_folder must be a folder inside /share")
    if not 0 <= o["photos_auto_sync_minutes"] <= 1440:
        raise SetupError("photos_auto_sync_minutes must be between 0 and 1440")
    return o


# -- module code: git sync and change detection --------------------------------------


def git(args, cwd=None, token=""):
    cmd = ["git", "-c", "safe.directory=*"]
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        cmd += ["-c", f"http.extraHeader=Authorization: Basic {basic}"]
    result = subprocess.run(
        cmd + args, cwd=cwd, capture_output=True, text=True, timeout=600, check=False
    )
    if result.returncode:
        message = (result.stderr or result.stdout).strip().replace(token, "***") if token else (
            result.stderr or result.stdout
        ).strip()
        raise SetupError("git " + args[0] + " failed: " + message[-500:])
    return result.stdout.strip()


def sync_modules(o):
    """Clone or fast-forward the modules repository.

    Returns True when the folder was freshly cloned: the Odoo app may have started
    without it and must be restarted to add it to its addons path."""
    path = Path(o["modules_path"])
    repo, branch, token = o["modules_repo"], o["modules_branch"], o["github_token"]
    cloned = False
    if (path / ".git").is_dir():
        git(["fetch", "--quiet", "origin", branch], cwd=path, token=token)
        current = git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=path)
        if current != branch:
            git(["checkout", "--quiet", branch], cwd=path)
        git(["merge", "--ff-only", "--quiet", f"origin/{branch}"], cwd=path)
    elif path.exists() and any(path.iterdir()):
        raise SetupError(
            f"{path} is not empty and not a git clone; empty it or clear modules_repo"
        )
    else:
        path.mkdir(parents=True, exist_ok=True)
        git(["clone", "--quiet", "--branch", branch, repo, str(path)], token=token)
        cloned = True
    commit = git(["rev-parse", "--short", "HEAD"], cwd=path)
    log(f"Modules: {repo} @ {branch} ({commit}) in {path}" + (" (new clone)" if cloned else ""))
    return cloned


def code_hash(modules_path):
    """Fingerprint of the SmartRestaurant module files (content, not timestamps)."""
    root = Path(modules_path)
    digest = hashlib.sha256()
    if not root.is_dir():
        return ""
    for module in sorted(p for p in root.iterdir() if p.name.startswith(SR_PREFIX) and p.is_dir()):
        for f in sorted(module.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc":
                digest.update(str(f.relative_to(root)).encode() + b"\0")
                digest.update(hashlib.sha256(f.read_bytes()).digest())
    return digest.hexdigest()


def read_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def write_state(state):
    STATE.write_text(json.dumps(state, indent=2))


# -- Home Assistant Supervisor ---------------------------------------------------------


def supervisor(method, path):
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        raise SetupError("Supervisor API is not available")
    request = urllib.request.Request(
        SUPERVISOR + path, method=method, headers={"Authorization": f"Bearer {token}"}
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        body = json.loads(response.read() or b"{}")
    if body.get("result") not in (None, "ok"):
        raise SetupError(f"Supervisor {path}: {body.get('message')}")
    return body.get("data") or {}


def find_app(name):
    apps = supervisor("GET", "/addons").get("addons", [])
    matches = [a for a in apps if a["slug"] == name or a["slug"].endswith("_" + name)]
    if not matches:
        raise SetupError(f"Home Assistant app '{name}' not found")
    if len(matches) > 1:
        raise SetupError(f"Several apps match '{name}': " + ", ".join(a["slug"] for a in matches))
    return matches[0]["slug"]


def app_url(slug):
    info = supervisor("GET", f"/addons/{slug}/info")
    hostname = info.get("hostname")
    if not hostname:
        raise SetupError(f"Cannot determine the hostname of {slug}")
    return f"http://{hostname}:8069"


def restart_app(slug):
    log(f"Restarting {slug} to load the new module code")
    supervisor("POST", f"/addons/{slug}/restart")


# -- Odoo web API ------------------------------------------------------------------------


class Odoo:
    def __init__(self, url, database):
        self.url = url
        self.database = database
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )
        self.counter = 0

    def wait(self, timeout):
        deadline = time.monotonic() + timeout
        server_error = False
        while True:
            try:
                with self.opener.open(
                    f"{self.url}/web/login?db={self.database}", timeout=10
                ) as response:
                    if response.status == 200:
                        return
            except urllib.error.HTTPError as error:
                if error.code >= 500 and not server_error:
                    server_error = True
                    log(
                        f"Odoo answers with error {error.code}: the database may need a module "
                        "upgrade that the web interface cannot start. See the log of the "
                        "Odoo app."
                    )
            except (urllib.error.URLError, OSError):
                pass
            if time.monotonic() > deadline:
                detail = " (it answers with a server error)" if server_error else ""
                raise SetupError(f"Odoo at {self.url} did not answer within {timeout}s{detail}")
            time.sleep(5)

    def rpc(self, path, params, timeout=900):
        self.counter += 1
        payload = json.dumps(
            {"jsonrpc": "2.0", "method": "call", "params": params, "id": self.counter}
        ).encode()
        request = urllib.request.Request(
            self.url + path, data=payload, headers={"Content-Type": "application/json"}
        )
        with self.opener.open(request, timeout=timeout) as response:
            body = json.loads(response.read())
        if body.get("error"):
            data = body["error"].get("data") or {}
            raise SetupError(data.get("message") or body["error"].get("message") or "Odoo error")
        return body.get("result")

    def login(self, login, password):
        result = self.rpc(
            "/web/session/authenticate",
            {"db": self.database, "login": login, "password": password},
        )
        if not result or not result.get("uid"):
            raise SetupError("Odoo login failed: check database, login and password")

    def call(self, model, method, *args, **kwargs):
        return self.rpc(
            f"/web/dataset/call_kw/{model}/{method}",
            {"model": model, "method": method, "args": list(args), "kwargs": kwargs},
        )


def activate_languages(odoo, codes):
    if not codes:
        return
    found = odoo.call(
        "res.lang", "search_read", [["code", "in", codes]], ["code", "active"],
        context={"active_test": False},
    )
    known = {row["code"]: row for row in found}
    for code in codes:
        if code not in known:
            log(f"Language {code} is unknown to Odoo, skipped")
    missing = [known[c]["id"] for c in codes if c in known and not known[c]["active"]]
    if not missing:
        log("Languages: already active")
        return
    wizard = odoo.call("base.language.install", "create", [{"lang_ids": [[6, 0, missing]]}])
    wizard_id = wizard[0] if isinstance(wizard, list) else wizard
    odoo.call("base.language.install", "lang_install", [wizard_id])
    log("Languages activated: " + ", ".join(c for c in codes if c in known and not known[c]["active"]))


def ensure_modules(odoo, wanted, upgrade):
    """Upgrade installed SmartRestaurant modules when their code changed, then install
    the wanted modules that are missing (dependencies come along)."""
    odoo.call("ir.module.module", "update_list")
    domain = ["|", ["name", "in", wanted], ["name", "=like", SR_PREFIX + "%"]]
    rows = odoo.call("ir.module.module", "search_read", domain, ["name", "state"])
    by_name = {r["name"]: r for r in rows}
    missing = [m for m in wanted if m not in by_name]
    if missing:
        raise SetupError(
            "Modules not found by Odoo: " + ", ".join(missing)
            + " (are they in the Odoo addons path?)"
        )
    installed = [r for r in rows if r["state"] == "installed" and r["name"].startswith(SR_PREFIX)]
    if upgrade and installed:
        log("Code changed, upgrading: " + ", ".join(r["name"] for r in installed))
        odoo.call("ir.module.module", "button_immediate_upgrade", [r["id"] for r in installed])
    to_install = [m for m in wanted if by_name[m]["state"] != "installed"]
    if to_install:
        log("Installing: " + ", ".join(to_install))
        odoo.call(
            "ir.module.module", "button_immediate_install", [by_name[m]["id"] for m in to_install]
        )
    if not to_install and not (upgrade and installed):
        log("Modules: up to date")


def configure_translation(odoo, o):
    installed = odoo.call(
        "ir.module.module", "search_count",
        [["name", "=", "smart_restaurant_translate"], ["state", "=", "installed"]],
    )
    if not installed:
        if o["libretranslate_url"] or o["translate_existing"]:
            log("SmartRestaurant Auto Translate is not installed: LibreTranslate settings skipped")
        return
    if o["libretranslate_url"]:
        values = {
            "sr_translate_enabled": True,
            "sr_translate_url": o["libretranslate_url"],
            "sr_translate_api_key": o["libretranslate_api_key"] or False,
        }
        settings = odoo.call("res.config.settings", "create", [values])
        settings_id = settings[0] if isinstance(settings, list) else settings
        odoo.call("res.config.settings", "execute", [settings_id])
        result = odoo.call("res.config.settings", "action_sr_translate_test", [settings_id])
        params = (result or {}).get("params", {})
        log(f"LibreTranslate {o['libretranslate_url']}: {params.get('message', 'configured')}")
        if params.get("type") == "danger":
            raise SetupError("LibreTranslate connection test failed")
    if o["translate_existing"]:
        settings = odoo.call("res.config.settings", "create", [{}])
        settings_id = settings[0] if isinstance(settings, list) else settings
        result = odoo.call("res.config.settings", "action_sr_translate_existing", [settings_id])
        log("Translate existing names: " + (result or {}).get("params", {}).get("message", "done"))


PHOTO_SUBFOLDERS = ("dishes", "ingredients", "categories")


def prepare_photo_folder(folder):
    """Create the photo folder and its subfolders in /share (Odoo sees /share read-only)."""
    try:
        for name in PHOTO_SUBFOLDERS:
            os.makedirs(os.path.join(folder, name), exist_ok=True)
    except OSError as error:
        log(f"Photo folder {folder} not created: {error}")
        return False
    return True


def configure_photos(odoo, o):
    folder = o["photos_folder"]
    if not folder:
        return
    installed = odoo.call(
        "ir.module.module", "search_count",
        [["name", "=", "smart_restaurant_catalog"], ["state", "=", "installed"]],
    )
    if not installed:
        return
    prepare_photo_folder(folder)
    minutes = o["photos_auto_sync_minutes"]
    values = {
        "sr_photo_folder": folder,
        "sr_photo_auto_sync": minutes > 0,
        "sr_photo_sync_interval": minutes if minutes > 0 else 10,
    }
    settings = odoo.call("res.config.settings", "create", [values])
    settings_id = settings[0] if isinstance(settings, list) else settings
    odoo.call("res.config.settings", "execute", [settings_id])
    every = f"every {minutes} min" if minutes > 0 else "off"
    log(f"Photo folder: {folder} (subfolders {', '.join(PHOTO_SUBFOLDERS)}), auto sync {every}")
    if o["photos_sync"]:
        try:
            result = odoo.call("res.config.settings", "action_sr_photo_sync", [settings_id])
        except SetupError as error:
            log(f"Photo sync skipped: {error}")
            return
        log("Photos: " + (result or {}).get("params", {}).get("message", "synced"))


def show_menu_screen(odoo):
    installed = odoo.call(
        "ir.module.module", "search_count",
        [["name", "=", "smart_restaurant_menu"], ["state", "=", "installed"]],
    )
    if not installed:
        return
    settings = odoo.call("res.config.settings", "create", [{}])
    settings_id = settings[0] if isinstance(settings, list) else settings
    rows = odoo.call("res.config.settings", "read", [settings_id], ["sr_menu_board_url"])
    if rows and rows[0].get("sr_menu_board_url"):
        log("Menu screen: " + rows[0]["sr_menu_board_url"])


# -- main ---------------------------------------------------------------------------------


def run(o, odoo_factory=Odoo):
    state = read_state()
    key = o["database"]
    previous = state.get(key, {})
    slug = find_app(o["odoo_app"]) if o["odoo_app"] else None

    cloned = sync_modules(o) if o["modules_repo"] else False
    current = code_hash(o["modules_path"])
    # The first run counts as a change: the running Odoo may hold older code.
    changed = bool(current) and current != previous.get("code_hash")
    if (changed or cloned) and slug:
        restart_app(slug)
        time.sleep(10)

    url = o["odoo_url"] or app_url(slug)
    odoo = odoo_factory(url, o["database"])
    log(f"Waiting for Odoo at {url}")
    odoo.wait(o["wait_timeout"])
    odoo.login(o["login"], o["password"])
    log(f"Logged in to {o['database']} as {o['login']}")

    activate_languages(odoo, o["languages"])
    if o["modules"]:
        ensure_modules(odoo, o["modules"], upgrade=changed)
    configure_translation(odoo, o)
    configure_photos(odoo, o)
    show_menu_screen(odoo)

    state[key] = {"code_hash": current, "finished": time.strftime("%Y-%m-%d %H:%M:%S")}
    write_state(state)
    log("SmartRestaurant setup finished")


def main():
    try:
        options = load_options(json.loads(OPTIONS.read_text()))
        run(options)
    except SetupError as error:
        log("ERROR: " + str(error))
        sys.exit(1)


if __name__ == "__main__":
    main()
