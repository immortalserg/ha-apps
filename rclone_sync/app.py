"""Rclone Sync: ingress-only controller; no shell execution or exposed RC API."""
import configparser
import contextlib
import hashlib
import json
import ipaddress
import os
import re
import secrets
import urllib.request
import urllib.error
import signal
import shutil
import tempfile
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, urlencode

from auto_sync import make_local_watch, drive_changes, DriveError, remote_fingerprint
from drive_policy import duplicate_groups, rename_group, blocked_object, eligible, policy_denial
from drive_links import LINK_SUFFIXES, is_link_mode, native_entries, build_plan, apply_plan, in_scope

DATA = Path(os.environ.get("RCLONE_SYNC_DATA", "/data"))
ROOTS = [Path(p).resolve() for p in os.environ.get("RCLONE_SYNC_ROOTS", "/share:/media").split(":")]
CONFIG = DATA / "rclone.conf"
STATE = DATA / "jobs.json"
WEB = Path(__file__).parent / "web"
RCLONE = os.environ.get("RCLONE_SYNC_BINARY", "rclone")
ALLOWED = os.environ.get("RCLONE_SYNC_INGRESS_IP", "172.30.32.2")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}\Z")
ID = re.compile(r"[a-f0-9]{32}\Z")
MODES = {"copy", "sync", "bisync"}
QUICK_OAUTH = {"onedrive", "dropbox", "box", "pcloud", "yandex"}
# Terminal control sequences are not meaningful in a plain-text web journal.
ANSI_CSI = re.compile(r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]")
ANSI_OSC = re.compile(r"(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)")

def clean_log(text):
    """Remove ANSI commands without changing ordinary text, newlines or Unicode."""
    return ANSI_CSI.sub("", ANSI_OSC.sub("", text))

def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def atomic(path, value):
    temp = path.with_name(path.name + ".tmp")
    with open(temp, "w", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as f:
        f.write(value)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(temp, 0o600)
    os.replace(temp, path)

def parser():
    return configparser.RawConfigParser(strict=True, interpolation=None)

def config():
    c = parser()
    if CONFIG.exists():
        with CONFIG.open(encoding="utf-8") as f:
            c.read_file(f)
    return c

def write_config(c):
    import io
    out = io.StringIO()
    c.write(out, space_around_delimiters=True)
    atomic(CONFIG, out.getvalue())

def validate_name(name):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError("Invalid remote name: use letters, numbers, '.', '_' or '-'.")
    return name

def endpoint(value, c):
    if not isinstance(value, str) or not value or len(value) > 1024 or any(ord(a) < 32 for a in value):
        raise ValueError("Invalid path.")
    if value.startswith("/"):
        p = Path(value).resolve()
        if not any(p == root or root in p.parents for root in ROOTS):
            raise ValueError("Local files must be inside /share or /media.")
        if not p.is_dir():
            raise ValueError("Local directory must already exist: " + str(p))
        return str(p)
    name, sep, sub = value.partition(":")
    if not sep or name not in c.sections():
        raise ValueError("Use an existing remote, e.g. drive:Documents.")
    if sub.startswith("/") or ".." in sub.split("/") or "\\" in sub:
        raise ValueError("Use a remote-relative directory without '..'.")
    return name + ":" + sub.strip("/")

def join_path(base, relative):
    # A colon is a separator only at the remote root, not in a directory name.
    return base + ("" if base.endswith("/") or (not base.startswith("/") and base.count(":") == 1 and base.endswith(":")) else "/") + relative

def relative_to_root(source, root):
    prefix = root if root.endswith("/") or (not root.startswith("/") and root.count(":") == 1 and root.endswith(":")) else root + "/"
    if not source.startswith(prefix) or source == root:
        raise ValueError("Выберите отдельные папки внутри одного хранилища.")
    relative = source[len(prefix):]
    if not relative or any(part in ("", ".", "..") or "\\" in part for part in relative.split("/")):
        raise ValueError("Некорректный путь выбранной папки.")
    return relative

def job_options(data):
    mode = data.get("mode")
    if mode not in MODES:
        raise ValueError("Выберите Copy, Sync или Bisync.")
    try:
        minutes, limit = int(data.get("interval", 60)), int(data.get("max_delete", 20))
    except (ValueError, TypeError):
        raise ValueError("Invalid interval or deletion limit.")
    if not 5 <= minutes <= 43200 or not 1 <= limit <= 100:
        raise ValueError("Interval: 5–43200 minutes. Deletion limit: 1–100.")
    return mode, minutes, limit

AUTO_DEFAULTS = dict(watch_local=False, watch_drive=False, watch_remote=False, watch_delay=10, drive_interval=30, periodic=True)

def monitored_paths(job):
    # Copy/Sync are one-way: destination edits must not trigger overwrites.
    return (job["source"], job["target"]) if job["mode"] == "bisync" else (job["source"],)

def drive_remotes(job, c):
    names = {path.partition(":")[0] for path in monitored_paths(job) if not path.startswith("/")}
    return sorted(n for n in names if n in c and c[n].get("type") == "drive" and c[n].get("token"))

def remote_poll_paths(job, c):
    direct = set(drive_remotes(job, c))
    return sorted({p for p in monitored_paths(job) if not p.startswith("/")
                   and p.partition(":")[0] in c and p.partition(":")[0] not in direct})

def google_docs_options(data, old, source, target, mode, c):
    value = data.get("google_docs", (old or {}).get("google_docs", "export"))
    if value not in ("export", "links"):
        raise ValueError("Выберите формат Google Документов.")
    def drive(path):
        name = path.partition(":")[0]
        return not path.startswith("/") and name in c and c[name].get("type") == "drive"
    available = (drive(source) and target.startswith("/")) or (mode == "bisync" and source.startswith("/") and drive(target))
    if value == "links" and not available:
        raise ValueError("Режим ссылок доступен для загрузки Google Drive в локальную папку или двусторонней синхронизации с ней.")
    return value

def google_transfer_flags(job):
    return ["--drive-skip-gdocs=true"] if is_link_mode(job) else []

def auto_options(data, old, source, target, mode, c):
    opts = {}
    job = dict(source=source, target=target, mode=mode)
    local = any(p.startswith("/") for p in monitored_paths(job))
    drive = bool(drive_remotes(job, c))
    remote = bool(remote_poll_paths(job, c))
    if "trigger_mode" in data:
        trigger = data["trigger_mode"]
        if trigger not in ("changes", "schedule", "both"):
            raise ValueError("Выберите способ запуска: по изменениям, по времени или оба.")
        watch = trigger != "schedule"
        if watch and not (local or drive or remote):
            raise ValueError("Отслеживание изменений недоступно для выбранного источника. Выберите запуск по времени.")
        # One explicit choice controls all available detectors. The server,
        # not UI-provided booleans, determines which sides can be watched.
        opts.update(watch_local=watch and local, watch_drive=watch and drive, watch_remote=watch and remote, periodic=trigger != "changes")
    else:
        # Legacy API and saved settings remain compatible.
        for key in ("watch_local", "watch_drive", "watch_remote", "periodic"):
            value = data.get(key, (old or {}).get(key, AUTO_DEFAULTS[key]))
            if not isinstance(value, bool):
                raise ValueError("Некорректные настройки автосинхронизации.")
            opts[key] = value
    for key, lo, hi in (("watch_delay", 5, 300), ("drive_interval", 15, 600)):
        try:
            value = int(data.get(key, (old or {}).get(key, AUTO_DEFAULTS[key])))
        except (ValueError, TypeError):
            raise ValueError("Некорректный интервал отслеживания.")
        if not lo <= value <= hi:
            raise ValueError("Задержка: 5–300 с. Проверка облака: 15–600 с.")
        opts[key] = value
    if opts["watch_local"] and not local:
        raise ValueError("Для отслеживания локальных изменений выберите локальный источник или Bisync с локальным каталогом.")
    if opts["watch_drive"] and not drive:
        raise ValueError("Отслеживание облачных изменений доступно для Google Drive с OAuth на стороне источника или в Bisync.")
    if opts["watch_remote"] and not remote:
        raise ValueError("Выберите облачное хранилище для отслеживания метаданных.")
    if not any(opts[k] for k in ("watch_local", "watch_drive", "watch_remote", "periodic")):
        raise ValueError("Выберите хотя бы один способ автоматического запуска.")
    return opts

def auto_signature(job):
    return (job["source"], job["target"], job["mode"], job.get("scope", "tree"),
            job.get("google_docs", "export"), tuple(effective_exclusions(job)), *(job.get(k, v) for k, v in AUTO_DEFAULTS.items()))

def new_job(name, source, target, mode, minutes, limit, ident=None, scope="tree", auto=None, google_docs="export"):
    return dict(id=ident or uuid.uuid4().hex, name=name, mode=mode, source=source, target=target,
                interval=minutes, max_delete=limit, scope=scope, enabled=False, previewed=False,
                initialized=False, status="new", last_run=None, next_run=None, exit_code=None, exclusions=[], blocked_files=[], google_docs=google_docs, doc_protected=[], doc_links={}, link_history=google_docs == "links", job_type="selected",
                **(auto or AUTO_DEFAULTS))

def path_parts(value):
    """Compare normalized components, including equivalent remote paths."""
    if value.startswith("/"):
        return ("local", *Path(value).parts)
    name, _, sub = value.partition(":")
    return ("remote", name, *(part for part in sub.split("/") if part not in ("", ".")))

def scoped_overlap(a, scope_a, b, scope_b):
    pa, pb = path_parts(a), path_parts(b)
    if pa == pb:
        return True
    if len(pa) < len(pb) and pb[:len(pa)] == pa:
        return scope_a != "files"
    if len(pb) < len(pa) and pa[:len(pb)] == pb:
        return scope_b != "files"
    return False

def overlaps(a, b):
    return scoped_overlap(a, "tree", b, "tree")

def jobs_conflict(a, b):
    sa, sb = a.get("scope", "tree"), b.get("scope", "tree")
    for ka in ("source", "target"):
        for kb in ("source", "target"):
            if ka == kb == "source" and a["mode"] != "bisync" and b["mode"] != "bisync":
                continue
            if scoped_overlap(a[ka], sa, b[kb], sb):
                return True
    return False

def exclusion_paths(value, mode):
    """Literal relative paths, not user-supplied glob syntax or rclone flags."""
    if not isinstance(value, list) or len(value) > 200:
        raise ValueError("Можно исключить до 200 папок и файлов.")
    result = set()
    for path in value:
        if not isinstance(path, str) or not path or len(path) > 1024 or any(ord(ch) < 32 or ord(ch) == 127 for ch in path):
            raise ValueError("Некорректный путь исключения.")
        parts = path.rstrip("/").split("/")
        if any(part in ("", ".", "..") or "\\" in part for part in parts) or path.endswith("//"):
            raise ValueError("Исключения задаются относительно корня задания, без '/' в начале и без '..'.")
        if mode == "bisync" and path == "RCLONE_TEST":
            raise ValueError("Нельзя исключать защитный файл Bisync RCLONE_TEST.")
        result.add(path)
    return sorted(result)

def literal_glob(path):
    # Escape rclone glob syntax as literal characters, including trailing spaces
    # (filter files trim whitespace). Slash is only a path separator.
    return "".join("\\" + ch if ch in "*?[]{}" else "\\x20" if ch == " " else ch for ch in path)

def effective_exclusions(job):
    return sorted(set(job.get("exclusions", [])) | set(job.get("blocked_files", [])) | set(job.get("doc_protected", [])))

def scope_filters(job, bisync=False):
    # For existing root-files jobs, retain their original filter arguments.
    direct = ["- /*/", "+ /*", "- **"] if job.get("scope") == "files" else []
    exclusions = effective_exclusions(job)
    link_rules = ["- *" + suffix for suffix in LINK_SUFFIXES] if is_link_mode(job) or job.get("link_history") else []
    if not exclusions and not link_rules:
        return [arg for rule in direct for arg in ("--filter", rule)]
    rules = link_rules + ["- /" + literal_glob(path) + ("**" if path.endswith("/") else "") for path in exclusions] + direct
    # Bisync tracks the contents of its special filters file. The same rules
    # also guard the source-size check and Copy/Sync.
    path = Path(job["_preview_filter"]) if job.get("_preview_filter") else DATA / "filters" / (job["id"] + ".txt")
    content = "\n".join(rules) + "\n"
    if not path.exists() or path.read_text(encoding="utf-8") != content:
        atomic(path, content)
    return ["--filters-file" if bisync else "--filter-from", str(path)]

def command(args):
    return [RCLONE, "--config", str(CONFIG), *args]

def rclone_error(stderr):
    """Classify known failures; never return raw provider output or credentials."""
    message = (stderr or "").casefold()
    rules = (
        (("cannotdownloadabusivefile", "identified as malware or spam"),
         "Google Drive заблокировал подозрительный файл (403 / ABUSIVE_FILE). Проверьте его или исключите из задания; защита Google не обходится."),
        (("accessnotconfigured", "service_disabled", "servicedisabled",
          "drive api has not been used", "drive api is disabled", "drive.googleapis.com has not been used"),
         "Google Drive API отключён (403 / API_DISABLED). Включите Google Drive API в том же проекте Google Cloud, где создан OAuth Client ID."),
        (("invalid_client", "unauthorized_client", "deleted_client"),
         "OAuth-клиент отклонён (INVALID_CLIENT). Проверьте Client ID и Client Secret, затем повторно подключите хранилище."),
        (("invalid_grant", "invalid_token", "token has been expired or revoked",
          "token expired and refresh token is not set",
          "token is expired", "invalid credentials", "autherror"),
         "Ошибка OAuth (TOKEN_INVALID). Откройте «Настроить» и повторите авторизацию; проверьте OAuth-клиент."),
        (("ratelimitexceeded", "rate_limit_exceeded", "userratelimitexceeded",
          "quotaexceeded", "resource_exhausted", "too many requests", "error 429", "status code 429"),
         "Превышен лимит запросов провайдера (RATE_LIMIT). Повторите позже; проверьте квоты API."),
        (("insufficientpermissions", "insufficientfilepermissions", "insufficient authentication scopes",
          "access_token_scope_insufficient", "insufficient_scope"),
         "Недостаточно разрешений (INSUFFICIENT_PERMISSIONS). Проверьте согласие OAuth и доступ к папке; при необходимости повторите авторизацию."),
        (("directory not found", "object not found", "file not found", "error 404", "status code 404"),
         "Каталог не найден (NOT_FOUND). Проверьте путь и права аккаунта."),
        (("x509:", "certificate signed by unknown authority", "tls handshake", "certificate verify failed"),
         "Ошибка TLS (TLS_ERROR). Проверьте сертификаты сервера, дату и время Home Assistant."),
        (("no such host", "temporary failure in name resolution", "server misbehaving"),
         "Ошибка DNS (DNS_ERROR). Проверьте доступ Home Assistant к интернету и DNS."),
        (("connection refused", "connection reset", "network is unreachable", "no route to host",
          "i/o timeout", "context deadline exceeded", "client.timeout"),
         "Ошибка сети (NETWORK_ERROR). Проверьте подключение Home Assistant к облаку."),
        (("error 401", "status code 401", "401 unauthorized", "401 (unauthorized)"),
         "Провайдер отклонил авторизацию (401). Повторно подключите хранилище через «Настроить»."),
        (("error 403", "status code 403", "403 forbidden", "403 (forbidden)", "permission denied", "access denied"),
         "Доступ запрещён (403 / FORBIDDEN). Проверьте включение API, разрешения аккаунта и выбранную папку."),
        (("failed to get token", "oauth2: cannot fetch token", "couldn't fetch token"),
         "Не удалось обновить OAuth-токен (TOKEN_REFRESH). Проверьте сеть и OAuth-клиент; если ошибка сохраняется, повторите авторизацию."),
        (("didn't find section in config file", "failed to find config section", "invalid character",
          "failed to parse token", "couldn't find backend"),
         "Ошибка конфигурации rclone (CONFIG_ERROR). Проверьте настройки хранилища."),
    )
    for patterns, hint in rules:
        if any(pattern in message for pattern in patterns):
            return hint
    return "Rclone не смог выполнить запрос (RCLONE_ERROR). Проверьте настройки, права, путь и доступ к интернету."


def invoke(args, timeout=30):
    # Only the allowlisted diagnostic is visible in the UI, never raw stderr.
    try:
        p = subprocess.run(command(args), capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ValueError("Время ожидания rclone истекло (TIMEOUT). Проверьте сеть и повторите проверку.")
    if p.returncode:
        raise ValueError(rclone_error(p.stderr))
    return p.stdout

def log_path(job_id):
    if not ID.fullmatch(job_id):
        raise ValueError("Invalid job ID.")
    return DATA / "logs" / (job_id + ".log")

def validate_web_redirect(value):
    """Match Google's HTTPS/hostname requirement; do not make a network request."""
    if not isinstance(value, str) or not value or len(value) > 2048 or any(ord(x) < 33 for x in value):
        raise ValueError("Invalid redirect URL.")
    try:
        p = urlsplit(value)
        host = p.hostname
        port = p.port
    except ValueError:
        raise ValueError("Invalid redirect URL.")
    if (not host or p.username or p.password or p.query or p.fragment or
            not p.path.endswith("/oauth-callback") or "\\" in p.path or
            (port is not None and not 1 <= port <= 65535)):
        raise ValueError("Invalid redirect URL: use the full /oauth-callback path.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    loopback = (host == "localhost" or (ip is not None and ip.is_loopback))
    if not loopback and (ip is not None or "." not in host):
        raise ValueError("Google requires a domain name, not a local IP address. Enter your HTTPS Tailscale or other Home Assistant domain.")
    if p.scheme != "https" and not (p.scheme == "http" and loopback):
        raise ValueError("Automatic Google OAuth needs an HTTPS Home Assistant URL.")
    return value


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def local_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def option_text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


class ConnectionWizard:
    """One transactional rclone configuration session; never expose tokens or CLI output."""
    ACTIVE = {"working", "question", "oauth", "web_oauth", "exchanging", "cancelling"}
    LOCAL_LINK = re.compile(r"http://127\.0\.0\.1:53682/auth\?state=[A-Za-z0-9_-]+")
    GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
    GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"

    def __init__(self, ctrl):
        self.ctrl = ctrl
        self.session = None
        self.process = None
        self.directory = None
        self.providers_cache = None
        # A forced container stop may leave a temporary configuration behind.
        for path in DATA.glob("setup-*"):
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True)

    def busy(self):
        return bool(self.session and self.session["phase"] in self.ACTIVE)

    def providers(self):
        with self.ctrl.lock:
            if self.providers_cache is None:
                obj = json.loads(invoke(["config", "providers"]))
                self.providers_cache = [
                    {"name": p["Name"], "description": p.get("Description", p["Name"])}
                    for p in obj if not p.get("Hide") and NAME.fullmatch(p["Name"])
                ]
            return self.providers_cache

    def status(self):
        with self.ctrl.lock:
            self.expire()
            if not self.session:
                return None
            return {k: self.session[k] for k in ("id", "name", "phase", "question", "auth_url", "error", "kind")
                    if k in self.session}

    def check(self, ident, phases):
        if not self.session or self.session["id"] != ident or self.session["phase"] not in phases:
            raise ValueError("This connection session is no longer active.")
        self.expire()
        if self.session["phase"] not in phases:
            raise ValueError("This connection session has expired.")
        return self.session

    def expire(self):
        if self.busy() and self.session["phase"] != "cancelling" and time.monotonic() > self.session["deadline"]:
            self._cancel("Connection timed out. Start again.")

    def cleanup(self):
        if self.directory:
            shutil.rmtree(self.directory, ignore_errors=True)
            self.directory = None
        self.process = None
        if self.session:
            for k in ("secret", "client_id", "state", "redirect", "option", "auth_url"):
                self.session.pop(k, None)

    def _cancel(self, message):
        self.session["error"] = message
        if self.process is not None:
            self.session["phase"] = "cancelling"
            with contextlib.suppress(ProcessLookupError):
                self.process.terminate()
        else:
            self.session["phase"] = "error"
            self.cleanup()

    def cancel(self, ident):
        with self.ctrl.lock:
            self.check(ident, self.ACTIVE)
            self._cancel("Connection cancelled.")

    def new_session(self, name, kind, replace=False):
        self.ctrl.idle()
        name = validate_name(name)
        c = config()
        if replace and name not in c:
            raise ValueError("Remote not found.")
        if not replace and name in c:
            raise ValueError("Remote already exists.")
        self.session = {"id": uuid.uuid4().hex, "name": name, "phase": "working",
                        "kind": kind, "deadline": time.monotonic() + 900, "replace": replace}
        return self.session

    def begin(self, data):
        with self.ctrl.lock:
            name = validate_name(data.get("name"))
            replace = data.get("replace") is True
            if replace:
                c = config()
                if name not in c:
                    raise ValueError("Remote not found.")
                backend = c[name]["type"]
            else:
                backend = str(data.get("backend", ""))
            if backend not in {p["name"] for p in self.providers()}:
                raise ValueError("Unsupported backend.")
            if backend == "drive" and data.get("advanced") is not True:
                client_id = data.get("client_id")
                secret = data.get("client_secret")
                if bool(client_id) != bool(secret):
                    raise ValueError("Supply both Google OAuth Client ID and Client Secret.")
                if not client_id:
                    old = config()
                    if not replace or not old[name].get("client_id") or not old[name].get("client_secret"):
                        raise ValueError("Google Drive requires your own OAuth Desktop Client ID and Client Secret. Create them in Google Cloud.")
            s = self.new_session(name, "rclone", replace)
            self.directory = Path(tempfile.mkdtemp(prefix="setup-", dir=DATA))
            atomic(self.directory / "rclone.conf", CONFIG.read_text(encoding="utf-8"))
            if replace:
                args = ["config", "update", name, "--non-interactive"]
                if backend != "drive" or data.get("advanced") is True:
                    args.append("--all")
                elif data.get("client_id") or data.get("client_secret"):
                    for k in ("client_id", "client_secret"):
                        v = data.get(k, "")
                        if not isinstance(v, str) or len(v) > 1024 or any(ord(x) < 32 for x in v):
                            self._cancel("Invalid OAuth client field.")
                            raise ValueError("Invalid OAuth client field.")
                        if v: args.append(k + "=" + v)
            else:
                args = ["config", "create", name, backend, "--non-interactive"]
                if data.get("advanced") is True or (backend != "drive" and backend not in QUICK_OAUTH):
                    args.append("--all")
                elif backend == "drive":
                    # Quick Drive wizard: optional desktop OAuth credentials.
                    for k in ("client_id", "client_secret"):
                        v = data.get(k, "")
                        if not isinstance(v, str) or len(v) > 1024 or any(ord(x) < 32 for x in v):
                            self._cancel("Invalid OAuth client field.")
                            raise ValueError("Invalid OAuth client field.")
                        if v:
                            args.append(k + "=" + v)
            self._launch(args)
            return self.status()

    def _launch(self, args):
        s = self.session
        s["phase"] = "working"
        for k in ("question", "auth_url", "error", "option", "state", "redirect"):
            s.pop(k, None)
        ident = s["id"]
        # The process is started before releasing the lock so cancellation always owns it.
        out = self.directory / "stdout"
        err = self.directory / "stderr"
        with out.open("w") as stdout, err.open("w") as stderr:
            self.process = subprocess.Popen(
                [RCLONE, "--config", str(self.directory / "rclone.conf"), *args],
                stdout=stdout, stderr=stderr, env={**os.environ, "BROWSER": "/bin/false"})
        threading.Thread(target=self.worker, args=(ident, self.process, out, err), daemon=True).start()

    def _continue(self, result):
        s = self.session
        self._launch(["config", "update", s["name"], "--continue", "--state=" + s["state"], "--result=" + result])

    def answer(self, data):
        with self.ctrl.lock:
            s = self.check(data.get("id"), {"question"})
            value = data.get("value", "")
            if not isinstance(value, str) or len(value) > 100_000 or "\x00" in value:
                raise ValueError("Invalid answer.")
            if s["option"].get("Required") and not value.strip():
                raise ValueError("This field is required.")
            self._continue(value)
            return self.status()

    def worker(self, ident, process, out, err):
        auth_seen = False
        try:
            while process.poll() is None:
                with self.ctrl.lock:
                    if not self.session or self.session["id"] != ident:
                        process.terminate()
                        return
                    self.expire()
                    cancelling = self.session["phase"] == "cancelling"
                if cancelling:
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                    break
                if not auth_seen:
                    # CLI output contains secrets; only extract the fixed local link, never display output.
                    m = self.LOCAL_LINK.search(err.read_text(errors="replace"))
                    if m:
                        try:
                            auth, redirect, expected = self.resolve_oauth(m[0])
                            with self.ctrl.lock:
                                if self.session["id"] == ident and self.session["phase"] == "working":
                                    self.session.update(phase="oauth", auth_url=auth, redirect=redirect,
                                                        state=expected)
                                    auth_seen = True
                        except (OSError, ValueError):
                            pass
                time.sleep(.15)
            process.wait()
            with self.ctrl.lock:
                s = self.session
                if not s or s["id"] != ident:
                    return
                self.process = None
                if s["phase"] == "cancelling":
                    s["phase"] = "error"
                    self.cleanup()
                    return
                if process.returncode:
                    raise ValueError("Rclone could not authorize or configure this remote. Check the credentials and try again.")
                try:
                    result = json.loads(out.read_text())
                except (ValueError, OSError):
                    raise ValueError("Unexpected configuration response from rclone.")
                state = result.get("State", "")
                if not state:
                    c = parser()
                    c.read(self.directory / "rclone.conf", encoding="utf-8")
                    if s["name"] not in c:
                        raise ValueError("Rclone did not produce the remote configuration.")
                    self.finish(dict(c[s["name"]]))
                    return
                option = result.get("Option") or {}
                s["state"] = state
                s["option"] = option
                if option.get("Name") == "config_is_local":
                    # The application starts the local OAuth listener, not the user's computer.
                    self._continue("true")
                    return
                if option.get("Name") == "config_shared_client_id":
                    raise ValueError("The shared Google Drive OAuth client is being retired. Start again with your own Google Cloud OAuth Client ID and Secret.")
                if option.get("Name") == "config_token":
                    raise ValueError("This provider requires an unsupported authorization method. Use its client settings or import a remote.")
                # Passwords/tokens from existing config must never become UI defaults.
                secret = option.get("IsPassword") or any(w in str(option.get("Name", "")).lower()
                    for w in ("secret", "password", "token", "private_key"))
                examples = [] if secret else [{"value": option_text(x.get("Value")), "help": x.get("Help", "")}
                    for x in option.get("Examples", [])]
                default = "" if secret else option_text(option.get("Value") if option.get("Value") is not None else option.get("Default"))
                s.update(phase="question", question={"name": option.get("Name", "Value"),
                    "help": option.get("Help", ""), "default": default, "examples": examples,
                    "required": bool(option.get("Required")), "secret": bool(secret),
                    "exclusive": bool(option.get("Exclusive")), "type": option.get("Type", "string")},
                    error="Check the previous answer." if result.get("Error") else "")
        except Exception as exc:
            with self.ctrl.lock:
                if self.session and self.session["id"] == ident:
                    self.session.update(phase="error", error=str(exc) if isinstance(exc, ValueError) else "Connection failed.")
                    self.cleanup()

    @staticmethod
    def resolve_oauth(link):
        # Never follow a redirect or use an arbitrary URL supplied by the browser.
        if not ConnectionWizard.LOCAL_LINK.fullmatch(link):
            raise ValueError("Invalid OAuth link.")
        try:
            with local_opener().open(link, timeout=3):
                raise ValueError("Expected an OAuth redirect.")
        except urllib.error.HTTPError as error:
            if error.code not in (301, 302, 303, 307, 308):
                raise ValueError("OAuth provider redirect failed.")
            url = error.headers.get("Location", "")
        p = urlsplit(url)
        q = parse_qs(p.query)
        redirect = q.get("redirect_uri", [""])[0]
        dest = urlsplit(redirect)
        expected = parse_qs(urlsplit(link).query)["state"][0]
        if (p.scheme != "https" or not p.hostname or p.username or p.password or
                dest.scheme != "http" or dest.hostname not in ("127.0.0.1", "localhost") or
                dest.port != 53682 or dest.path not in ("", "/") or dest.query or dest.fragment or
                q.get("state", [""])[0] != expected):
            raise ValueError("The provider does not use a supported local OAuth redirect.")
        return url, redirect, expected

    def paste_callback(self, data):
        with self.ctrl.lock:
            s = self.check(data.get("id"), {"oauth"})
            value = data.get("url", "")
            if not isinstance(value, str) or len(value) > 16000:
                raise ValueError("Paste the complete return URL.")
            p = urlsplit(value.strip())
            expected = urlsplit(s["redirect"])
            q = parse_qs(p.query)
            if (p.scheme != expected.scheme or p.netloc != expected.netloc or
                    (p.path or "/") != (expected.path or "/") or p.fragment or
                    q.get("state") != [s["state"]] or not (q.get("code") or q.get("error"))):
                raise ValueError("Return URL does not match this authorization session.")
            # Forward only OAuth fields to the known loopback listener.
            params = {k: q[k][0] for k in ("code", "state", "error", "error_description") if k in q}
            url = "http://127.0.0.1:53682/?" + urlencode(params)
            ident = s["id"]
        try:
            with local_opener().open(url, timeout=15):
                pass
        except (urllib.error.URLError, OSError):
            # rclone may close its listener after receiving the callback.
            pass
        with self.ctrl.lock:
            if self.session and self.session["id"] == ident and self.session["phase"] == "oauth":
                self.session["phase"] = "working"
            return self.status()

    def begin_web(self, data):
        with self.ctrl.lock:
            name = validate_name(data.get("name"))
            client_id = data.get("client_id", "")
            secret = data.get("client_secret", "")
            redirect = data.get("redirect", "")
            if not isinstance(client_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+\.apps\.googleusercontent\.com", client_id):
                raise ValueError("Enter a Google OAuth Web Client ID.")
            if not isinstance(secret, str) or not secret or len(secret) > 1024 or any(ord(x) < 32 for x in secret):
                raise ValueError("Enter the Google OAuth Client Secret.")
            redirect = validate_web_redirect(redirect)
            s = self.new_session(name, "google_web", data.get("replace") is True)
            state = secrets.token_urlsafe(32)
            params = {"client_id": client_id, "redirect_uri": redirect, "response_type": "code",
                      "scope": "https://www.googleapis.com/auth/drive", "access_type": "offline",
                      "prompt": "consent", "state": state}
            s.update(phase="web_oauth", state=state, client_id=client_id, secret=secret,
                     redirect=redirect, auth_url=self.GOOGLE_AUTH + "?" + urlencode(params))
            return self.status()

    def paste_web_callback(self, data):
        """Recover the authorization code through the authenticated Ingress UI.

        When Home Assistant rejects a cross-site redirect (401), the URL is still
        present in the browser. Do not fetch it; validate its exact destination and
        state, then use the existing server-side Google token exchange.
        """
        ident = data.get("id")
        with self.ctrl.lock:
            s = self.session
            if not s or s["id"] != ident or s.get("kind") != "google_web":
                raise ValueError("This Google authorization session is no longer active.")
            # A normal redirect and the UI recovery can happen at the same time.
            if s["phase"] in ("done", "exchanging", "error"):
                return self.status()
            s = self.check(ident, {"web_oauth"})
            value = data.get("url", "")
            if not isinstance(value, str) or not value.strip() or len(value) > 16000:
                raise ValueError("Paste the complete Google return URL.")
            try:
                p = urlsplit(value.strip())
                expected = urlsplit(s["redirect"])
                q = parse_qs(p.query, max_num_fields=40)
            except ValueError:
                raise ValueError("Invalid Google return URL.")
            if (p.scheme != expected.scheme or p.netloc != expected.netloc or
                    p.path != expected.path or p.fragment or
                    q.get("state") != [s["state"]] or
                    not (len(q.get("code", [])) == 1 or len(q.get("error", [])) == 1)):
                raise ValueError("Return URL does not match the registered Redirect URI or this authorization session. Copy the full browser URL including state and code.")
        try:
            self.web_callback(q)
        except ValueError:
            with self.ctrl.lock:
                if self.session and self.session["id"] == ident and self.session["phase"] in ("done", "exchanging", "error"):
                    return self.status()
            raise
        return self.status()

    def web_callback(self, query):
        with self.ctrl.lock:
            s = self.session
            self.expire()
            if (not s or s["phase"] != "web_oauth" or
                    not secrets.compare_digest(query.get("state", [""])[0], s["state"])):
                raise ValueError("Invalid or expired OAuth state.")
            if query.get("error") or not query.get("code"):
                s.update(phase="error", error="Google authorization was declined.")
                self.cleanup()
                raise ValueError("Google authorization was declined.")
            code = query["code"][0]
            s["phase"] = "exchanging"
            ident = s["id"]
            body = urlencode({"code": code, "client_id": s["client_id"], "client_secret": s["secret"],
                "redirect_uri": s["redirect"], "grant_type": "authorization_code"}).encode()
            client_id, secret = s["client_id"], s["secret"]
        try:
            req = urllib.request.Request(self.GOOGLE_TOKEN, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
            with urllib.request.urlopen(req, timeout=20) as response:
                token = json.load(response)
            if not token.get("access_token") or not token.get("refresh_token"):
                raise ValueError("Google did not return a refresh token. Authorize again.")
            expiry = datetime.fromtimestamp(time.time() + int(token["expires_in"]), timezone.utc).isoformat()
            config_token = {"access_token": token["access_token"], "refresh_token": token["refresh_token"],
                           "token_type": token.get("token_type", "Bearer"), "expiry": expiry}
            with self.ctrl.lock:
                self.check(ident, {"exchanging"})
                self.finish({"type": "drive", "scope": "drive", "client_id": client_id,
                             "client_secret": secret, "token": json.dumps(config_token, separators=(",", ":"))})
        except Exception:
            with self.ctrl.lock:
                if self.session and self.session["id"] == ident:
                    self.session.update(phase="error", error="Google token exchange failed. Check the OAuth client and redirect URI.")
                    self.cleanup()
            raise ValueError("Google token exchange failed.")

    def finish(self, props):
        s = self.session
        c = config()
        name = s["name"]
        if name in c and not s["replace"]:
            raise ValueError("Remote already exists.")
        c[name] = props
        write_config(c)
        # A different account may now point to a different tree. Require preview again.
        if s["replace"]:
            for j in self.ctrl.jobs.values():
                if any(j[k].startswith(name + ":") for k in ("source", "target")):
                    j.update(enabled=False, previewed=False, initialized=False, next_run=None, status="new")
                    self.ctrl.pending.pop(j["id"], None)
                    self.ctrl.monitor_status.pop(j["id"], None)
            self.ctrl.save()
        s["phase"] = "done"
        self.cleanup()


class Controller:
    def __init__(self):
        DATA.mkdir(parents=True, exist_ok=True)
        for sub in ("logs", "bisync", "filters"):
            (DATA / sub).mkdir(mode=0o700, exist_ok=True)
        if not CONFIG.exists():
            atomic(CONFIG, "")
        self.lock = threading.RLock()
        self.process = None
        self.active = None
        self.cancelled = False
        self.stop_event = threading.Event()
        self.poll_process = None
        self.lsf_time_format = None
        self.pending = {}
        self.monitor_status = {}
        self.setup = ConnectionWizard(self)
        self.jobs = json.loads(STATE.read_text()) if STATE.exists() else {}
        for j in self.jobs.values():
            j.setdefault("exclusions", [])
            j.setdefault("blocked_files", [])
            j.setdefault("google_docs", "export")
            j.setdefault("doc_protected", [])
            j.setdefault("doc_links", {})
            j.setdefault("link_history", j["google_docs"] == "links")
            for k, v in AUTO_DEFAULTS.items():
                j.setdefault(k, v)
            if not j["periodic"]:
                j["next_run"] = None
            if j.get("status") == "running":
                j.update(status="interrupted", enabled=False, previewed=False)
                if j["mode"] == "bisync":
                    j["initialized"] = False
        self.save()

    def save(self):
        atomic(STATE, json.dumps(self.jobs, ensure_ascii=False, indent=2))

    def idle(self):
        if self.active:
            raise ValueError("A task is running. Stop it or wait for completion.")
        if self.setup.busy():
            raise ValueError("A connection wizard is active. Finish or cancel it first.")
        self.cancel_poll()

    def cancel_poll(self):
        # Called under the controller lock. A transfer or interactive action
        # may preempt a background listing, which is not a failed monitor.
        p = self.poll_process
        if p is None:
            return
        self.poll_process = None
        if p.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(p.pid, signal.SIGTERM)
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(p.pid, signal.SIGKILL)
                p.wait()

    def remotes(self):
        with self.lock:
            c = config()
            return [{"name": n, "type": c[n].get("type", "?")} for n in c.sections()]

    def add_drive(self, data):
        with self.lock:
            self.idle()
            name = validate_name(data.get("name"))
            c = config()
            if name in c:
                raise ValueError("Remote already exists.")
            try:
                token = json.loads(data.get("token", ""))
                if not isinstance(token, dict) or not token.get("access_token") or not token.get("refresh_token"):
                    raise ValueError()
            except (TypeError, ValueError):
                raise ValueError("Paste the OAuth JSON token containing access_token and refresh_token.")
            props = {"type": "drive", "scope": "drive", "token": json.dumps(token, separators=(",", ":"))}
            for k in ("client_id", "client_secret"):
                v = data.get(k, "").strip()
                if "\n" in v or "\r" in v:
                    raise ValueError("Invalid OAuth client field.")
                if v:
                    props[k] = v
            if bool(props.get("client_id")) != bool(props.get("client_secret")):
                raise ValueError("Supply both custom OAuth client fields, or neither.")
            c[name] = props
            write_config(c)

    def import_config(self, value):
        with self.lock:
            self.idle()
            incoming = parser()
            try:
                incoming.read_string(value)
            except (configparser.Error, TypeError):
                raise ValueError("Invalid or encrypted rclone.conf. Import an unencrypted INI file.")
            if not incoming.sections() or incoming.defaults():
                raise ValueError("No valid remote sections found.")
            c = config()
            for n in incoming.sections():
                validate_name(n)
                if n in c or not incoming[n].get("type"):
                    raise ValueError("Duplicate remote or missing type: " + n)
            for n in incoming.sections():
                c[n] = dict(incoming[n])
            write_config(c)

    def remove_remote(self, name):
        with self.lock:
            self.idle()
            validate_name(name)
            if any(j[k].startswith(name + ":") for j in self.jobs.values() for k in ("source", "target")):
                raise ValueError("Remove or edit tasks using this remote first.")
            c = config()
            if not c.remove_section(name):
                raise ValueError("Remote not found.")
            write_config(c)

    def list_dirs(self, value):
        # Serialize short rclone config reads with remote changes and OAuth refresh.
        with self.lock:
            self.idle()
            p = endpoint(value, config())
            if p.startswith("/"):
                dirs = []
                for item in sorted(Path(p).iterdir(), key=lambda x: x.name.casefold()):
                    if item.is_dir() and not item.is_symlink():
                        dirs.append(item.name)
            else:
                dirs = [x.rstrip("/") for x in invoke(["lsf", p, "--dirs-only", "--max-depth", "1"]).splitlines() if x]
            return {"path": p, "dirs": dirs[:2000], "truncated": len(dirs) > 2000}

    def list_entries(self, value):
        """Read only the immediate children for the exclusion picker."""
        with self.lock:
            self.idle()
            p = endpoint(value, config())
            if p.startswith("/"):
                with os.scandir(p) as items:
                    entries = [{"name": e.name, "dir": e.is_dir(follow_symlinks=False)}
                               for e in items if not e.is_symlink() and (e.is_dir() or e.is_file())]
            else:
                data = json.loads(invoke(["lsjson", p, "--max-depth", "1", "--no-modtime", "--no-mimetype"]))
                entries = [{"name": e["Name"], "dir": bool(e["IsDir"])} for e in data]
            entries = [e for e in entries if isinstance(e["name"], str) and e["name"] and e["name"] not in (".", "..") and
                       not any(ch in e["name"] for ch in ("/", "\\")) and not any(ord(ch) < 32 for ch in e["name"])]
            entries.sort(key=lambda e: (not e["dir"], e["name"].casefold()))
            return dict(path=p, entries=entries[:2000], truncated=len(entries)>2000)

    def mkdir(self, path, name):
        with self.lock:
            self.idle()
            parent = endpoint(path, config())
            if (not isinstance(name, str) or not name.strip() or name in (".", "..") or
                    len(name) > 200 or any(ord(x) < 32 for x in name) or "/" in name or "\\" in name):
                raise ValueError("Invalid folder name.")
            if parent.startswith("/"):
                child = Path(parent) / name
                if child.exists() or child.is_symlink():
                    raise ValueError("Folder already exists.")
                child.mkdir()
                return str(child)
            child = parent + ("" if parent.endswith(":") else "/") + name
            invoke(["mkdir", child])
            return child

    def prepare_markers(self, ident):
        with self.lock:
            self.idle()
            j = self.get(ident)
            if j["mode"] != "bisync" or j["initialized"]:
                raise ValueError("Markers can only be prepared for an uninitialized bisync job.")
            c = config()
            for key in ("source", "target"):
                p = endpoint(j[key], c)
                # The root must be listable. Never create a missing root implicitly.
                files = invoke(["lsf", p, "--max-depth", "1", "--files-only"]).splitlines()
                if "RCLONE_TEST" not in files:
                    marker = join_path(p, "RCLONE_TEST")
                    invoke(["touch", marker])
            j["previewed"] = False
            self.save()

    def put_job(self, data):
        with self.lock:
            self.idle()
            c = config()
            ident = data.get("id") or uuid.uuid4().hex
            if not ID.fullmatch(ident):
                raise ValueError("Invalid job ID.")
            old = self.jobs.get(ident)
            name = str(data.get("name", "")).strip()
            mode = data.get("mode")
            a, b = endpoint(data.get("source"), c), endpoint(data.get("target"), c)
            if not name or len(name) > 100 or mode not in MODES or overlaps(a, b):
                raise ValueError("Provide a name, valid mode and two non-overlapping paths.")
            mode, minutes, limit = job_options(data)
            scope = data.get("scope", (old or {}).get("scope", "tree"))
            if scope not in ("tree", "files"):
                raise ValueError("Некорректный выбор содержимого.")
            exclusions = exclusion_paths(data.get("exclusions", (old or {}).get("exclusions", [])), mode)
            job_type = data.get("job_type", (old or {}).get("job_type", "whole"))
            if job_type not in ("whole", "selected"):
                raise ValueError("Некорректный тип задания.")
            auto = auto_options(data, old, a, b, mode, c)
            google_docs=google_docs_options(data, old, a, b, mode, c)
            fields = dict(id=ident, name=name, mode=mode, source=a, target=b, interval=minutes, max_delete=limit, scope=scope, exclusions=exclusions, job_type=job_type, google_docs=google_docs, **auto)
            for other in self.jobs.values():
                if other["id"] != ident and jobs_conflict(fields, other):
                    # Existing legacy overlapping jobs may edit non-path settings,
                    # but creating a root job over folder jobs is unsafe.
                    if not old or any(old.get(k, "tree" if k == "scope" else None) != fields[k] for k in ("source", "target", "mode", "scope")):
                        raise ValueError("Пути пересекаются с заданием «" + other["name"] + "». Удалите прежнее задание (файлы сохранятся) или выберите другой каталог.")
            changed = not old or old.get("google_docs", "export") != google_docs or old.get("scope", "tree") != scope or old.get("exclusions", []) != exclusions or any(old[k] != fields[k] for k in ("mode", "source", "target", "max_delete"))
            if changed:
                same_paths = old and old["source"] == a and old["target"] == b
                fields["blocked_files"] = list(old.get("blocked_files", [])) if same_paths else []
                fields["doc_protected"] = list(old.get("doc_protected", [])) if same_paths and google_docs == "links" else []
                fields["doc_links"] = dict(old.get("doc_links", {})) if same_paths else {}
                fields["link_history"] = google_docs == "links" or bool(same_paths and old.get("link_history"))
                fields.update(enabled=False, previewed=False, initialized=False, status="new", last_run=None, next_run=None, exit_code=None)
            else:
                fields = {**old, **fields}
                if not fields["periodic"]:
                    fields["next_run"] = None
                elif fields["enabled"] and (fields["interval"] != old["interval"] or not old.get("periodic", True)):
                    fields["next_run"] = time.time() + minutes * 60
            if changed or not old or auto_signature(old) != auto_signature(fields):
                self.pending.pop(ident, None)
                self.monitor_status.pop(ident, None)
            self.jobs[ident] = fields
            self.save()
            return fields

    def put_jobs_batch(self, data):
        """Create disabled independent jobs; keep the source tree under one destination."""
        with self.lock:
            self.idle()
            c = config()
            root = data.get("source_root")
            if root not in [str(p) for p in ROOTS] + [n + ":" for n in c.sections()]:
                raise ValueError("Выберите хранилище источника.")
            endpoint(root, c)
            values = data.get("sources")
            root_files = data.get("root_files", False)
            if not isinstance(root_files, bool):
                raise ValueError("Некорректный выбор файлов в корне.")
            if not isinstance(values, list) or len(values) > 30 or (not values and not root_files):
                raise ValueError("Выберите до 30 папок и/или файлы в корне.")
            base = endpoint(data.get("target"), c)
            if not base.startswith("/") and base.partition(":")[2]:
                relative_to_root(base, base.partition(":")[0] + ":")
            mode, minutes, limit = job_options(data)
            # Canonical paths and all conflicts are checked before any directory is created.
            pairs = []
            for value in values:
                source = endpoint(value, c)
                relative = relative_to_root(source, root)
                if source != value:
                    raise ValueError("Выбранный путь изменился. Выберите папки заново.")
                target = join_path(base, relative)
                if len(target) > 1024:
                    raise ValueError("Путь назначения слишком длинный.")
                if base.startswith("/"):
                    p = Path(target)
                    if p.resolve() != p or not p.is_relative_to(Path(base)):
                        raise ValueError("Путь назначения содержит символическую ссылку.")
                    for child in (p, *p.parents):
                        if child == Path(base):
                            break
                        if child.is_symlink() or (child.exists() and not child.is_dir()):
                            raise ValueError("Путь назначения занят файлом или ссылкой.")
                else:
                    if endpoint(target, c) != target:
                        raise ValueError("Некорректный путь назначения.")
                pairs.append((source, target, relative, "tree"))
            if root_files:
                pairs.append((root, base, "Файлы в корне", "files"))
            for i, (source, target, relative, scope) in enumerate(pairs):
                if any(scoped_overlap(source, scope, osrc, oscope) for osrc, _, _, oscope in pairs[:i]):
                    raise ValueError("Не выбирайте одновременно папку и её подпапку.")
                if overlaps(source, target) or any(scoped_overlap(target, scope, osrc, oscope) for osrc, _, _, oscope in pairs):
                    raise ValueError("Источник и назначение не должны пересекаться.")
                if any(scoped_overlap(target.casefold(), scope, otarget.casefold(), oscope) for _, otarget, _, oscope in pairs[:i]):
                    raise ValueError("Папки назначения совпадают или пересекаются.")
                candidate = dict(source=source, target=target, mode=mode, scope=scope)
                if any(jobs_conflict(candidate, j) for j in self.jobs.values()):
                    raise ValueError("Пути пересекаются с существующим заданием. Выберите другой каталог.")
            options = [auto_options(data, None, source, target, mode, c) for source, target, _, _ in pairs]
            doc_modes = [google_docs_options(data, None, source, target, mode, c) for source, target, _, _ in pairs]
            # This is an explicit user action. No files are transferred; prepare empty
            # destination directories for preview and bisync markers. Never delete
            # directories on failure (they might already contain files).
            if not base.startswith("/"):
                self.list_dirs(base)
            for _, target, _, scope in pairs:
                if scope == "files":
                    continue
                if target.startswith("/"):
                    Path(target).mkdir(parents=True, exist_ok=True)
                else:
                    invoke(["mkdir", target])
                endpoint(target, c)
            jobs = [new_job(relative[-100:], source, target, mode, minutes, limit, scope=scope, auto=auto, google_docs=docs)
                    for (source, target, relative, scope), auto, docs in zip(pairs, options, doc_modes)]
            previous = self.jobs.copy()
            self.jobs.update({j["id"]: j for j in jobs})
            try:
                self.save()
            except Exception:
                self.jobs = previous
                raise
            return jobs

    def delete_job(self, ident):
        with self.lock:
            self.idle()
            self.get(ident)
            del self.jobs[ident]
            self.pending.pop(ident, None)
            self.monitor_status.pop(ident, None)
            self.save()

    def get(self, ident):
        if not isinstance(ident, str) or ident not in self.jobs:
            raise ValueError("Task not found.")
        return self.jobs[ident]

    def schedule(self, ident, enabled):
        with self.lock:
            j = self.get(ident)
            if enabled and (not j["previewed"] or (j["mode"] == "bisync" and not j["initialized"])):
                raise ValueError("Complete the successful preview and, for bisync, initialization first.")
            j["enabled"] = bool(enabled)
            j["next_run"] = time.time() + j["interval"] * 60 if enabled and j.get("periodic", True) else None
            self.pending.pop(ident, None)
            self.monitor_status.pop(ident, None)
            self.save()

    def start(self, ident, kind, trigger="manual"):
        with self.lock:
            self.idle()
            j = self.get(ident)
            if kind not in ("preview", "run", "initialize"):
                raise ValueError("Unknown action.")
            if kind != "preview" and not j["previewed"]:
                raise ValueError("Run a successful dry run first.")
            if kind == "initialize" and (j["mode"] != "bisync" or j["initialized"]):
                raise ValueError("Initialization is only for uninitialized bisync jobs.")
            if kind == "run" and j["mode"] == "bisync" and not j["initialized"]:
                raise ValueError("Initialize bisync first.")
            # Validate paths again in case a mounted volume has disappeared.
            c = config()
            endpoint(j["source"], c)
            endpoint(j["target"], c)
            self.active, self.cancelled = ident, False
            j["status"] = "running"
            j["last_run"] = stamp()
            if kind != "preview":
                self.pending.pop(ident, None)
                j["last_trigger"] = trigger
            self.save()
            # Copy state: job edits are blocked while active.
            threading.Thread(target=self.worker, args=(dict(j), kind), daemon=True).start()

    def build_args(self, j, kind, work_override=None):
        args = [j["mode"], j["source"], j["target"], "--log-level", "INFO", "--stats", "2s", "--stats-one-line"]
        args += scope_filters(j, bisync=j["mode"] == "bisync") + google_transfer_flags(j)
        if j.get("scope") != "files":
            args += ["--create-empty-src-dirs"]
        if j["mode"] in ("sync", "bisync"):
            args += ["--max-delete", str(j["max_delete"])]
        if j["mode"] == "bisync":
            work = work_override or DATA / "bisync" / j["id"]
            work.mkdir(mode=0o700, exist_ok=True)
            args += ["--workdir", str(work), "--check-access", "--conflict-resolve", "none", "--conflict-loser", "num"]
            if not j["initialized"]:
                args += ["--resync", "--resync-mode", "newer"]
        if kind == "preview":
            args.append("--dry-run")
        return args

    def reset_blocked(self, ident):
        with self.lock:
            self.idle()
            j = self.get(ident)
            if not j.get("blocked_files"):
                return
            j.update(blocked_files=[], enabled=False, initialized=False, previewed=False, next_run=None, status="new")
            self.pending.pop(ident, None)
            self.monitor_status.pop(ident, None)
            self.save()

    def drive_paths(self, job):
        c = config()
        result = []
        for key in ("source", "target"):
            path = job[key]
            name = path.partition(":")[0]
            if not path.startswith("/") and name in c and c[name].get("type") == "drive":
                result.append((key, path, name, bool(c[name].get("token"))))
        return result

    def drive_preflight(self, job, paths, preview, log):
        # List only once per Drive side, never request file contents. Reserve
        # names from both sides so a renamed cloud file cannot overwrite a
        # pre-existing unrelated local file with the same suffix.
        def listing(path, drive=False, missing_ok=False):
            args = ["lsjson", path, "--no-modtime", "--no-mimetype"]
            args += ["--max-depth", "1"] if job.get("scope") == "files" else ["--recursive"]
            if drive:
                args.append("--drive-skip-shortcuts")
                if is_link_mode(job):
                    args += ["--drive-skip-gdocs=false", "--drive-export-formats", "link.html"]
            try:
                result = json.loads(invoke(args, timeout=300))
            except ValueError as exc:
                if missing_ok and "(NOT_FOUND)" in str(exc):
                    return []
                raise
            if not isinstance(result, list):
                raise ValueError("Invalid cloud listing.")
            return result
        entries, groups = {}, {}
        reserved = set()
        for key, path, name, oauth in paths:
            if not oauth:
                log("Автопереименование требует OAuth Google Drive: " + name)
                continue
            if self.cancelled:
                raise ValueError("Cancelled.")
            entries[key] = listing(path, True, key == "target" and job["mode"] != "bisync")
            groups[key] = duplicate_groups(entries[key], job)
        if not any(groups.values()):
            return
        for key in ("source", "target"):
            if key not in entries:
                entries[key] = listing(job[key], missing_ok=(key == "target" and job["mode"] != "bisync"))
            reserved.update(e["Path"].casefold() for e in entries[key] if isinstance(e.get("Path"), str))
        for key, path, name, oauth in paths:
            if not groups.get(key):
                continue
            auth = self.drive_auth(name, for_job=True)
            if not auth:
                raise ValueError("Не удалось получить OAuth-токен Google Drive для переименования.")
            access, shared_drive, _ = auth
            for relative, group in groups[key]:
                try:
                    rename_group(relative, group, access, reserved, job, preview,
                        log, shared_drive, cancelled=lambda: self.cancelled)
                except DriveError as e:
                    # No fallback to dedupe/move/delete or to another object's ID.
                    if e.status in (403, 404):
                        log("Недоступно переименование дубликата Google Drive: " + relative)
                        continue
                    raise ValueError("Google Drive: ошибка проверки или переименования дубликатов.") from None

    def google_link_plan(self, job, paths, log):
        """Generate a view of native documents, without downloading their content."""
        if not is_link_mode(job):
            return None, {}
        g = next((p for p in paths if
                  (p[0] == "source" and job["target"].startswith("/")) or
                  (p[0] == "target" and job["mode"] == "bisync" and job["source"].startswith("/"))), None)
        if not g:
            raise ValueError("Режим ссылок требует Google Drive и локальный каталог.")
        key, cloud, _, _ = g
        local = job["target"] if key == "source" else job["source"]
        args = ["lsjson", cloud, "--no-modtime", "--no-mimetype"]
        args += ["--max-depth", "1"] if job.get("scope") == "files" else ["--recursive"]
        # The visible-only comparison reliably detects even an ordinary .html or
        # .xlsx with the same name as a native document; no content is fetched.
        def listing(extra):
            if self.cancelled:
                raise ValueError("Cancelled.")
            data = json.loads(invoke(args + extra, timeout=300))
            if not isinstance(data, list):
                raise ValueError("Invalid cloud listing.")
            return data
        full = listing(["--drive-skip-gdocs=false", "--drive-export-formats", "link.html"])
        visible = listing(["--drive-skip-gdocs=true", "--drive-export-formats", "link.html"])
        native = native_entries(full, visible)
        # Keep previous exported Office files (or other configured export formats)
        # on disk, rather than letting an invisible native file delete/reupload them.
        exports = native_entries(listing(["--drive-skip-gdocs=false"]), visible)
        protected = set(job.get("doc_protected", []))
        for entry in exports:
            relative = entry["Path"]
            if in_scope(relative, job):
                dest = Path(local).joinpath(*relative.split("/"))
                if dest.exists() or dest.is_symlink():
                    if not dest.is_dir():
                        protected.add(relative)
        # A manual exclusion selected in the normal Office view also excludes
        # its related native object in the browser-link view.
        excluded_ids = {e["ID"] for e in exports if not in_scope(e["Path"], job)}
        native = [e for e in native if e["ID"] not in excluded_ids]
        if len(protected) > 10000:
            raise ValueError("Слишком много старых экспортов Google; разделите задание.")
        job["doc_protected"] = sorted(protected)
        plan = build_plan(local, native, job)
        log("Google Документы: ссылки в браузере (" + str(len(plan)) + "), защищено прежних экспортов: " + str(len(protected)))
        return local, plan

    def transfer_attempt(self, j, kind, work, out, structured):
        args = self.build_args(j, kind, work)
        blocked = set()
        unrelated_error = False
        if structured:
            # Explicitly keep protection enabled even for imported Drive configs.
            args += ["--use-json-log", "--drive-acknowledge-abuse=false"]
        with self.lock:
            if self.cancelled:
                raise ValueError("Cancelled before process start.")
            p = subprocess.Popen(command(args), stdout=subprocess.PIPE if structured else out,
                stderr=subprocess.STDOUT, start_new_session=True,
                **({"text": True, "encoding": "utf-8", "errors": "replace"} if structured else {}))
            self.process = p
        if structured:
            with p.stdout as stream:
                for line in stream:
                    try:
                        event = json.loads(line)
                        if not isinstance(event, dict):
                            raise ValueError()
                        obj = event.get("object")
                        # Bisync embeds ANSI colors even in --use-json-log. Strip
                        # formatting from messages (not object paths) before policy
                        # matching. Otherwise a colored abort summary looks unrelated.
                        message = clean_log(str(event.get("msg", ""))).strip()
                        event["msg"] = message
                        event["level"] = str(event.get("level", "")).casefold()
                        out.write(f"{event.get('time', '')} {str(event.get('level', '')).upper()}: "
                                  + (str(obj) + ": " if obj else "") + str(message) + "\n")
                        denied = blocked_object(event)
                        if denied and eligible(denied, j):
                            blocked.add(denied)
                        # Avoid treating unrelated critical errors as a blocked file.
                        # The generic abort summary follows a policy denial in Bisync.
                        if (event.get("level") in ("error", "critical")
                                and not policy_denial(message)
                                and not re.fullmatch(r"Bisync aborted\. Must run --resync to recover\.?|"
                                                     r"(?:Attempt \d+/\d+ failed with \d+ errors? and: )?not deleting (?:files|directories) as there were IO errors\.?",
                                                     str(message), re.I)):
                            unrelated_error = True
                    except (ValueError, TypeError, AttributeError):
                        out.write(line)
                    out.flush()
        code = p.wait()
        if code and blocked and unrelated_error:
            out.write("Обнаружен запрет скачивания, но есть и другая ошибка; автоматический повтор остановлен.\n")
            out.flush()
        return code, set() if unrelated_error else blocked

    def worker(self, j, kind):
        ident = j["id"]
        code = -1
        path = log_path(ident)
        actual_resync = kind == "initialize"
        try:
            with open(path, "w", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as out, contextlib.ExitStack() as prep:
                def log(message):
                    out.write(message + "\n")
                    out.flush()
                log(f"{stamp()} | {kind} | {j['mode']}")
                if kind != "preview":
                    log("Trigger: " + j.get("last_trigger", "manual"))
                drive_paths = self.drive_paths(j)
                if drive_paths:
                    self.drive_preflight(j, drive_paths, kind == "preview", log)
                before_protected = list(j.get("doc_protected", []))
                local_links, link_plan = self.google_link_plan(j, drive_paths, log)
                if j.get("doc_protected", []) != before_protected:
                    if kind == "preview":
                        # Do not change the live filter file/checksum during Dry Run.
                        j["_preview_filter"] = str(Path(prep.enter_context(tempfile.TemporaryDirectory(dir=DATA))) / "filters.txt")
                        if j["mode"] == "bisync":
                            j["initialized"] = False
                    else:
                        with self.lock:
                            current = self.jobs[ident]
                            current["doc_protected"] = j["doc_protected"][:]
                            if j["mode"] == "bisync" and j["initialized"]:
                                actual_resync = True
                                j["initialized"] = current["initialized"] = False
                                log("Bisync: автоматическая переинициализация для защиты ранее экспортированных документов.")
                            self.save()
                if kind == "preview":
                    for entry in link_plan.values():
                        log("План Google-ссылки: " + entry["path"])
                elif local_links is not None:
                    # Native document links only depend on a successful metadata
                    # listing, not on other file downloads. Persist newly created
                    # links before the regular transfer; defer stale-link deletion
                    # until that transfer completes successfully.
                    if self.cancelled:
                        raise ValueError("Cancelled.")
                    links = apply_plan(local_links, link_plan, j, log, prune=False)
                    j["doc_links"] = links
                    with self.lock:
                        self.jobs[ident]["doc_links"] = links
                        self.save()
                    log("Google Документы: доступно ссылок (" + str(len(link_plan)) + ").")
                if j.get("blocked_files"):
                    log("Автоматически пропущены (запрет скачивания): " + ", ".join(j["blocked_files"]))
                # A dry run never touches the production bisync listing database.
                # A newly blocked path changes both sides' filter, so retry using
                # the explicitly authorized no-deletion resync instead of bypassing
                # rclone's filter checksum / deletion safety checks.
                for attempt in range(11):
                    if j["mode"] == "sync":
                        listing = json.loads(invoke(["size", j["source"], "--json", *scope_filters(j), *google_transfer_flags(j)], timeout=300))
                        if not listing.get("count"):
                            if local_links is not None and link_plan:
                                log("Обычный источник пуст: зеркалирование пропущено для защиты назначения; обрабатываются только Google-ссылки.")
                                code = 0
                                break
                            raise ValueError("Empty source: mirror stopped to protect destination.")
                    with contextlib.ExitStack() as stack:
                        work = None
                        if j["mode"] == "bisync":
                            real = DATA / "bisync" / ident
                            if kind == "preview":
                                work = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=DATA / "bisync")))
                                if j["initialized"] and real.exists():
                                    shutil.copytree(real, work, dirs_exist_ok=True)
                            elif actual_resync and real.exists():
                                shutil.rmtree(real)
                        code, denied = self.transfer_attempt(j, kind, work, out, bool(drive_paths))
                    if code == 0 or self.cancelled or kind == "preview" or not denied or attempt == 10:
                        break
                    previous = set(j.get("blocked_files", []))
                    fresh = denied - previous
                    if not fresh or len(previous | fresh) > 200:
                        break
                    with self.lock:
                        if self.cancelled:
                            break
                        j["blocked_files"] = sorted(previous | fresh)
                        current = self.jobs[ident]
                        current["blocked_files"] = j["blocked_files"][:]
                        if j["mode"] == "bisync":
                            actual_resync = True
                            j["initialized"] = current["initialized"] = False
                        self.save()
                    for name in sorted(fresh):
                        log("ПРОПУЩЕН: " + name + " — провайдер запретил скачивание; существующие копии не удаляются.")
                    if actual_resync:
                        log("Bisync: автоматическая переинициализация с исключениями (без распространения удалений; при совпадении имён выбирается более новая версия).")
                    log("Продолжаем синхронизацию остальных файлов.")
                    code = -1  # a subsequent failure before transfer is not success
                if code == 0 and not self.cancelled and kind != "preview" and local_links is not None:
                    links = apply_plan(local_links, link_plan, j, log)
                    with self.lock:
                        self.jobs[ident]["doc_links"] = links
                        self.save()
        except Exception as e:
            code = -1
            with contextlib.suppress(Exception):
                with path.open("a", encoding="utf-8") as out:
                    out.write("\nError: " + str(e) + "\n")
        finally:
            with self.lock:
                job = self.jobs[ident]
                cancelled = self.cancelled
                job["exit_code"] = code
                job["status"] = "cancelled" if cancelled else ("preview_ok" if kind == "preview" and code == 0 else "success" if code == 0 else "error")
                if code == 0 and not cancelled:
                    if kind == "preview":
                        job["previewed"] = True
                    elif actual_resync:
                        job["initialized"] = True
                else:
                    job["enabled"] = False
                    job["previewed"] = False
                    if job["mode"] == "bisync" and kind != "preview":
                        job["initialized"] = False
                if not job["enabled"]:
                    self.pending.pop(ident, None)
                    self.monitor_status.pop(ident, None)
                job["next_run"] = time.time() + job["interval"] * 60 if job["enabled"] and job.get("periodic", True) else None
                self.active = self.process = None
                self.save()

    def stop(self):
        with self.lock:
            if self.stop_event.is_set():
                self.cancel_poll()
            if not self.active:
                return
            self.cancelled = True
            if self.process and self.process.poll() is None:
                p = self.process
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(p.pid, signal.SIGINT)
                def escalate():
                    try:
                        p.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        with contextlib.suppress(ProcessLookupError):
                            os.killpg(p.pid, signal.SIGKILL)
                threading.Thread(target=escalate, daemon=True).start()

    def watched_jobs(self):
        with self.lock:
            return [dict(j) for j in self.jobs.values() if j["enabled"] and j["previewed"]
                    and (j["mode"] != "bisync" or j["initialized"])]

    def queue_trigger(self, job, reason):
        with self.lock:
            current = self.jobs.get(job["id"])
            if not current or not current["enabled"] or not current["previewed"] or auto_signature(current) != auto_signature(job):
                return
            if current["mode"] == "bisync" and not current["initialized"]:
                return
            if not current.get({"local": "watch_local", "drive": "watch_drive", "remote": "watch_remote"}.get(reason, "")):
                return
            due = time.time() + current.get("watch_delay", 10)
            before = self.pending.get(job["id"])
            reasons = {reason}
            if before:
                reasons |= before["reasons"]
                # Local writes debounce until quiet; repeated cloud notifications
                # do not indefinitely postpone an already pending reconciliation.
                if reason != "local":
                    due = before["due"]
            self.pending[job["id"]] = dict(due=due, reasons=reasons)

    def report_monitor(self, job, kind, message, warning=False):
        with self.lock:
            current = self.jobs.get(job["id"])
            if current and current["enabled"] and auto_signature(current) == auto_signature(job):
                self.monitor_status.setdefault(job["id"], {})[kind] = dict(message=message, warning=warning)

    def local_loop(self):
        watches = {}
        retry = {}
        try:
            while not self.stop_event.is_set():
                jobs = self.watched_jobs()
                desired = {(j["id"], path, auto_signature(j)): j for j in jobs if j.get("watch_local")
                           for path in monitored_paths(j) if path.startswith("/")}
                for key in set(watches) - set(desired):
                    watches.pop(key)[0].close()
                retry = {key: when for key, when in retry.items() if key in desired}
                for key, job in desired.items():
                    if self.stop_event.is_set():
                        break
                    try:
                        if key not in watches:
                            if retry.get(key, 0) > time.monotonic():
                                continue
                            watches[key] = make_local_watch(key[1], job.get("scope") == "files", job["mode"] == "bisync", effective_exclusions(job))
                            retry.pop(key, None)
                            # Reconcile once after startup/re-enabling to cover offline edits.
                            self.queue_trigger(job, "local")
                        elif watches[key][0].poll():
                            self.queue_trigger(job, "local")
                        kind = watches[key][1]
                        self.report_monitor(job, "local", "Локальные изменения: Linux" if kind == "inotify" else "Локальные изменения: проверка каждые 30 с")
                    except (OSError, ValueError, AttributeError):
                        if key in watches:
                            watches.pop(key)[0].close()
                        retry[key] = time.monotonic() + 30
                        self.report_monitor(job, "local", "Не удалось наблюдать локальный каталог; повтор через 30 с.", True)
                self.stop_event.wait(1)
        finally:
            for watch, _ in watches.values():
                watch.close()

    def drive_auth(self, name, force=False, for_job=False):
        # Serialize rclone's refresh with jobs, remote settings and the OAuth wizard.
        # The network changes request itself runs outside this lock.
        with self.lock:
            if (self.active and not for_job) or self.setup.busy() or self.poll_process:
                return None
            try:
                c = config()
                props = c[name]
                token = json.loads(props.get("token", "{}"))
                expiry = token.get("expiry")
                expired = False
                if expiry:
                    expired = datetime.fromisoformat(expiry.replace("Z", "+00:00")).timestamp() <= time.time() + 20
                if force or expired or not token.get("access_token"):
                    # Let rclone use the existing OAuth client (including built-in clients)
                    # and persist its renewed token, rather than copying client secrets.
                    invoke(["about", name + ":", "--json"], timeout=20)
                    c = config()
                    props = c[name]
                    token = json.loads(props.get("token", "{}"))
                access = token["access_token"]
                drive_id = props.get("team_drive", "")
                # Rotation of the access token does not reset the change cursor.
                identity = hashlib.sha256(json.dumps([name, drive_id, token.get("refresh_token"),
                    props.get("root_folder_id"), props.get("client_id")]).encode()).hexdigest()
                if not isinstance(access, str) or not access or not token.get("refresh_token"):
                    raise ValueError()
                return access, drive_id, identity
            except (ValueError, TypeError, KeyError, OSError, AttributeError, configparser.Error):
                raise DriveError() from None

    def drive_loop(self):
        states = {}
        while not self.stop_event.is_set():
            jobs = self.watched_jobs()
            with self.lock:
                try:
                    c = config()
                    groups = {}
                    for j in jobs:
                        if j.get("watch_drive"):
                            for name in drive_remotes(j, c):
                                groups.setdefault(name, []).append(j)
                except (OSError, configparser.Error):
                    groups = {}
            states = {name: v for name, v in states.items() if name in groups}
            for name, group in groups.items():
                if self.stop_event.is_set():
                    break
                state = states.setdefault(name, dict(cursor=None, identity=None, next=0, subscribers=set(), failures=0, seen={}))
                subscribers = {(j["id"], auto_signature(j)) for j in group}
                new = subscribers - state["subscribers"]
                if (not new or state["failures"]) and state["next"] > time.monotonic():
                    continue
                try:
                    auth = self.drive_auth(name)
                    if auth is None:
                        continue
                    access, drive_id, identity = auth
                    cursor = state["cursor"] if state["identity"] == identity else None
                    try:
                        cursor, changed = drive_changes(access, cursor, drive_id, state["seen"])
                    except DriveError as e:
                        if e.status == 410:
                            cursor, changed = drive_changes(access, None, drive_id, state["seen"])
                        elif e.status == 401:
                            auth = self.drive_auth(name, force=True)
                            if auth is None:
                                continue
                            access, drive_id, new_identity = auth
                            if new_identity != identity:
                                cursor = None
                            identity = new_identity
                            cursor, changed = drive_changes(access, cursor, drive_id, state["seen"])
                        else:
                            raise
                    state.update(cursor=cursor, identity=identity, subscribers=subscribers, failures=0,
                                 next=time.monotonic() + min(j["drive_interval"] for j in group))
                    # Google reports changes for the account/shared drive. A
                    # conservative reconciliation also handles moves and removals.
                    for j in group:
                        self.report_monitor(j, "drive", "Google Drive: отслеживание изменений")
                        if changed or (j["id"], auto_signature(j)) in new:
                            self.queue_trigger(j, "drive")
                except DriveError:
                    state["failures"] += 1
                    delay = min(300, 30 * (2 ** min(4, state["failures"] - 1)))
                    state.update(next=time.monotonic() + delay)
                    # Don't discard an existing cursor on a temporary error.
                    for j in group:
                        self.report_monitor(j, "drive", f"Google Drive: не удалось проверить изменения; повтор через {delay} с.", True)
            self.stop_event.wait(1)

    def remote_scan(self, job, path):
        # Older rclone builds lack --time-format. Prefer the backend's full
        # timestamp precision whenever the installed version supports it.
        if self.lsf_time_format is None:
            help_text = subprocess.run([RCLONE, "lsf", "--help"], capture_output=True, timeout=5)
            self.lsf_time_format = b"--time-format" in help_text.stdout
        with tempfile.TemporaryFile(mode="w+t", encoding="utf-8", newline="", dir=DATA) as out, \
                tempfile.TemporaryFile(mode="w+b", dir=DATA) as err:
            with self.lock:
                current = self.jobs.get(job["id"])
                if (self.stop_event.is_set() or self.active or self.setup.busy() or self.poll_process
                        or not current or not current["enabled"] or not current["previewed"]
                        or not current.get("watch_remote") or auto_signature(current) != auto_signature(job)
                        or (current["mode"] == "bisync" and not current["initialized"])):
                    return None
                if path not in remote_poll_paths(current, config()):
                    return None
                args = ["lsf", path, "--recursive", "--format", "psti", "--csv", "--separator", ","]
                if self.lsf_time_format:
                    args += ["--time-format", "max"]
                args += scope_filters(current) + google_transfer_flags(current)
                p = subprocess.Popen(command(args), stdout=out, stderr=err, start_new_session=True)
                self.poll_process = p
            try:
                p.wait(timeout=120)
            except subprocess.TimeoutExpired:
                with self.lock:
                    if self.poll_process is not p:
                        return None
                    self.cancel_poll()
                raise ValueError("Cloud listing timed out.") from None
            except BaseException:
                with self.lock:
                    if self.poll_process is p:
                        self.cancel_poll()
                raise
            with self.lock:
                if self.poll_process is not p:
                    return None
                self.poll_process = None
            if p.returncode:
                err.seek(0)
                raise ValueError(rclone_error(err.read(65536).decode("utf-8", errors="replace")))
            out.seek(0)
            return remote_fingerprint(out, job["mode"] == "bisync")

    def remote_loop(self):
        states = {}
        while not self.stop_event.is_set():
            jobs = self.watched_jobs()
            with self.lock:
                try:
                    c = config()
                    desired = {(j["id"], path, auto_signature(j)): j for j in jobs if j.get("watch_remote")
                               for path in remote_poll_paths(j, c)}
                except (OSError, configparser.Error):
                    desired = {}
            states = {key: state for key, state in states.items() if key in desired}
            # Give every due path a turn, even if an interactive operation
            # has just preempted the previous background listing.
            for key, job in sorted(desired.items(), key=lambda item: states.get(item[0], {}).get("next", 0)):
                if self.stop_event.is_set():
                    break
                state = states.setdefault(key, dict(fingerprint=None, next=0, failures=0))
                if state["next"] > time.monotonic():
                    continue
                path = key[1]
                kind = "remote:" + path
                name = path.partition(":")[0]
                try:
                    result = self.remote_scan(job, path)
                    if result is None:
                        state["next"] = time.monotonic() + 1
                        continue
                    changed = result != state["fingerprint"]
                    state.update(fingerprint=result, failures=0, next=time.monotonic() + job["drive_interval"])
                    self.report_monitor(job, kind, f"{name}: проверка изменений каждые {job['drive_interval']} с")
                    if changed:
                        self.queue_trigger(job, "remote")
                except (ValueError, OSError, subprocess.SubprocessError, configparser.Error):
                    state["failures"] += 1
                    delay = min(300, 30 * (2 ** min(4, state["failures"] - 1)))
                    state["next"] = time.monotonic() + delay
                    self.report_monitor(job, kind, f"{name}: не удалось проверить изменения; повтор через {delay} с.", True)
            self.stop_event.wait(1)

    def loop(self):
        threading.Thread(target=self.local_loop, daemon=True).start()
        threading.Thread(target=self.drive_loop, daemon=True).start()
        threading.Thread(target=self.remote_loop, daemon=True).start()
        while not self.stop_event.wait(1):
            with self.lock:
                self.setup.expire()
                # Never run multiple rclone jobs concurrently or interrupt OAuth.
                if self.active or self.setup.busy():
                    continue
                now = time.time()
                due = []
                for j in self.jobs.values():
                    ident = j["id"]
                    if not j["enabled"] or not j["previewed"] or (j["mode"] == "bisync" and not j["initialized"]):
                        self.pending.pop(ident, None)
                        continue
                    event = self.pending.get(ident)
                    if event:
                        # Respect the quiet period even when periodic sync is due.
                        if event["due"] <= now:
                            due.append((event["due"], ident, "+".join(sorted(event["reasons"]))))
                        continue
                    if j.get("periodic", True) and j.get("next_run") and j["next_run"] <= now:
                        due.append((j["next_run"], ident, "schedule"))
                if due:
                    _, ident, trigger = min(due)
                    try:
                        self.start(ident, "run", trigger)
                    except ValueError:
                        job = self.jobs[ident]
                        job.update(enabled=False, status="error", next_run=None)
                        self.pending.pop(ident, None)
                        self.monitor_status.pop(ident, None)
                        self.save()

    def snapshot(self):
        with self.lock:
            jobs = []
            for j in self.jobs.values():
                pending = self.pending.get(j["id"]) if j["enabled"] else None
                jobs.append(dict(j, auto_pending=pending["due"] if pending else None,
                                 monitor_status=self.monitor_status.get(j["id"], {}) if j["enabled"] else {}))
            c = config()
            remotes = [dict(r, watch_drive=bool(c[r["name"]].get("token")) and r["type"] == "drive") for r in self.remotes()]
            return dict(jobs=jobs, remotes=remotes, active=self.active, setup=self.setup.status(), roots=[str(r) for r in ROOTS])

    def tail(self, ident):
        with self.lock:
            self.get(ident)
        p = log_path(ident)
        if not p.exists():
            return ""
        with p.open("rb") as f:
            f.seek(max(0, p.stat().st_size - 100_000))
            return clean_log(f.read().decode("utf-8", errors="replace"))

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # OAuth tokens and request bodies must never be logged.
        print(f"{self.command} {urlsplit(self.path).path}", flush=True)

    def send(self, code, payload, typ="application/json; charset=utf-8"):
        body = json.dumps(payload, ensure_ascii=False).encode() if typ.startswith("application/json") else payload
        self.send_response(code)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; form-action 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        if self.client_address[0] != ALLOWED:
            self.send(403, {"error": "Ingress only"})
            return False
        return True

    def do_GET(self):
        if not self.allowed(): return
        path = urlsplit(self.path).path
        query = parse_qs(urlsplit(self.path).query)
        try:
            if path in ("/", "/index.html"):
                self.send(200, (WEB/"index.html").read_bytes(), "text/html; charset=utf-8")
            elif path == "/icon.png":
                self.send(200, (WEB/"icon.png").read_bytes(), "image/png")
            elif path in ("/app.js", "/redirect.js", "/paths.js", "/style.css"):
                self.send(200, (WEB/path[1:]).read_bytes(), "text/javascript; charset=utf-8" if path.endswith(".js") else "text/css; charset=utf-8")
            elif path == "/oauth-callback":
                try:
                    self.server.ctrl.setup.web_callback(query)
                    msg = "Google Drive подключён. Закройте эту вкладку и вернитесь в Rclone Sync."
                except ValueError:
                    msg = "Не удалось подключить Google Drive. Вернитесь в Rclone Sync и проверьте настройки."
                self.send(200, ("<!doctype html><meta charset=utf-8><title>Rclone Sync</title><p>"+msg+"</p>").encode(), "text/html; charset=utf-8")
            elif path == "/api/providers":
                self.send(200, self.server.ctrl.setup.providers())
            elif path == "/api/setup":
                self.send(200, self.server.ctrl.setup.status())
            elif path == "/api/state":
                self.send(200, self.server.ctrl.snapshot())
            elif path == "/api/log":
                self.send(200, {"text": self.server.ctrl.tail(query.get("id", [""])[0])})
            elif path == "/api/dirs":
                self.send(200, self.server.ctrl.list_dirs(query.get("path", [""])[0]))
            elif path == "/api/entries":
                self.send(200, self.server.ctrl.list_entries(query.get("path", [""])[0]))
            else:
                self.send(404, {"error": "Not found"})
        except (ValueError, OSError) as e:
            self.send(400, {"error": str(e)})

    def do_POST(self):
        if not self.allowed(): return
        if self.headers.get("X-Rclone-Sync") != "1" or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            self.send(403, {"error": "Invalid request"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 1_000_000:
                raise ValueError("Invalid request size.")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict): raise ValueError("Invalid request.")
            c = self.server.ctrl
            path = urlsplit(self.path).path
            if path == "/api/setup/start": self.send(200, c.setup.begin(data)); return
            elif path == "/api/setup/google-web": self.send(200, c.setup.begin_web(data)); return
            elif path == "/api/setup/answer": self.send(200, c.setup.answer(data)); return
            elif path == "/api/setup/callback": self.send(200, c.setup.paste_callback(data)); return
            elif path == "/api/setup/web-callback": self.send(200, c.setup.paste_web_callback(data)); return
            elif path == "/api/setup/cancel": c.setup.cancel(data.get("id"))
            elif path == "/api/mkdir": self.send(200, {"path": c.mkdir(data.get("path"),data.get("name"))}); return
            elif path == "/api/drive": c.add_drive(data)
            elif path == "/api/import": c.import_config(data.get("config", ""))
            elif path == "/api/remove_remote": c.remove_remote(data.get("name"))
            elif path == "/api/job": c.put_job(data)
            elif path == "/api/jobs/batch": self.send(200, {"jobs": c.put_jobs_batch(data)}); return
            elif path == "/api/delete_job": c.delete_job(data.get("id"))
            elif path == "/api/reset_blocked": c.reset_blocked(data.get("id"))
            elif path == "/api/markers": c.prepare_markers(data.get("id"))
            elif path == "/api/schedule": c.schedule(data.get("id"), data.get("enabled") is True)
            elif path == "/api/start": c.start(data.get("id"), data.get("kind"))
            elif path == "/api/stop": c.stop()
            else:
                self.send(404, {"error": "Not found"})
                return
            self.send(200, {"ok": True})
        except (ValueError, TypeError, OSError, AttributeError) as e:
            self.send(400, {"error": str(e)})

def main():
    ctrl = Controller()
    server = ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("RCLONE_SYNC_PORT", "8099"))), Handler)
    server.ctrl = ctrl
    threading.Thread(target=ctrl.loop, daemon=True).start()
    def shutdown(*_):
        ctrl.stop_event.set()
        ctrl.stop()
        with ctrl.lock:
            if ctrl.setup.busy():
                ctrl.setup._cancel("Application stopping.")
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    print("Rclone Sync ready", flush=True)
    server.serve_forever()
    server.server_close()
    deadline = time.time() + 20
    while ctrl.active and time.time() < deadline:
        time.sleep(0.2)

if __name__ == "__main__":
    main()
