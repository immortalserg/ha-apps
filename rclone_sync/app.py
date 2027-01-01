"""Rclone Sync: ingress-only controller; no shell execution or exposed RC API."""
import configparser
import contextlib
import json
import os
import re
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
from urllib.parse import urlsplit, parse_qs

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

def overlaps(a, b):
    # Compare same-remote or local directory trees.
    if a.startswith("/") and b.startswith("/"):
        pa, pb = Path(a), Path(b)
        return pa == pb or pa in pb.parents or pb in pa.parents
    na, _, sa = a.partition(":")
    nb, _, sb = b.partition(":")
    if na != nb or a.startswith("/") or b.startswith("/"):
        return False
    return sa == sb or not sa or not sb or sa.startswith(sb + "/") or sb.startswith(sa + "/")

def command(args):
    return [RCLONE, "--config", str(CONFIG), *args]

def invoke(args, timeout=30):
    # Never include config/token output in exception messages.
    try:
        p = subprocess.run(command(args), capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ValueError("Rclone request timed out.")
    if p.returncode:
        raise ValueError("Rclone request failed; check the remote, permissions and path.")
    return p.stdout

def log_path(job_id):
    if not ID.fullmatch(job_id):
        raise ValueError("Invalid job ID.")
    return DATA / "logs" / (job_id + ".log")

class Controller:
    def __init__(self):
        DATA.mkdir(parents=True, exist_ok=True)
        for sub in ("logs", "bisync"):
            (DATA / sub).mkdir(mode=0o700, exist_ok=True)
        if not CONFIG.exists():
            atomic(CONFIG, "")
        self.lock = threading.RLock()
        self.process = None
        self.active = None
        self.cancelled = False
        self.stop_event = threading.Event()
        self.jobs = json.loads(STATE.read_text()) if STATE.exists() else {}
        for j in self.jobs.values():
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
                    marker = p + ("" if p.endswith((":", "/")) else "/") + "RCLONE_TEST"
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
            try:
                minutes = int(data.get("interval", 60))
                limit = int(data.get("max_delete", 20))
            except (ValueError, TypeError):
                raise ValueError("Invalid interval or deletion limit.")
            if not 5 <= minutes <= 43200 or not 1 <= limit <= 100:
                raise ValueError("Interval: 5–43200 minutes. Deletion limit: 1–100.")
            fields = dict(id=ident, name=name, mode=mode, source=a, target=b, interval=minutes, max_delete=limit)
            changed = not old or any(old[k] != fields[k] for k in ("mode", "source", "target", "max_delete"))
            if changed:
                fields.update(enabled=False, previewed=False, initialized=False, status="new", last_run=None, next_run=None, exit_code=None)
            else:
                fields = {**old, **fields}
                if fields["enabled"] and fields["interval"] != old["interval"]:
                    fields["next_run"] = time.time() + minutes * 60
            self.jobs[ident] = fields
            self.save()
            return fields

    def delete_job(self, ident):
        with self.lock:
            self.idle()
            self.get(ident)
            del self.jobs[ident]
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
            j["next_run"] = time.time() + j["interval"] * 60 if enabled else None
            self.save()

    def start(self, ident, kind):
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
            self.save()
            # Copy state: job edits are blocked while active.
            threading.Thread(target=self.worker, args=(dict(j), kind), daemon=True).start()

    def build_args(self, j, kind, work_override=None):
        args = [j["mode"], j["source"], j["target"], "--log-level", "INFO", "--stats", "2s", "--stats-one-line", "--create-empty-src-dirs"]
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

    def worker(self, j, kind):
        ident = j["id"]
        code = -1
        path = log_path(ident)
        try:
            with open(path, "w", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as out:
                out.write(f"{stamp()} | {kind} | {j['mode']}\n")
                out.flush()
                if j["mode"] == "sync":
                    # Never mirror an apparently empty source, even with dry-run disabled.
                    listing = json.loads(invoke(["size", j["source"], "--json"], timeout=300))
                    if not listing.get("count"):
                        raise ValueError("Empty source: mirror stopped to protect destination.")
                # A dry run never touches the production bisync listing database.
                with contextlib.ExitStack() as stack:
                    work = None
                    if j["mode"] == "bisync":
                        real = DATA / "bisync" / ident
                        if kind == "preview":
                            work = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=DATA / "bisync")))
                            if j["initialized"] and real.exists():
                                shutil.copytree(real, work, dirs_exist_ok=True)
                        elif kind == "initialize":
                            # Explicit reinitialization: discard only the old listing database.
                            if real.exists():
                                shutil.rmtree(real)
                    with self.lock:
                        if self.cancelled:
                            raise ValueError("Cancelled before process start.")
                        self.process = subprocess.Popen(command(self.build_args(j, kind, work)), stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
                        p = self.process
                    code = p.wait()
        except Exception as e:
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
                    elif kind == "initialize":
                        job["initialized"] = True
                else:
                    job["enabled"] = False
                    job["previewed"] = False
                    if job["mode"] == "bisync" and kind != "preview":
                        job["initialized"] = False
                job["next_run"] = time.time() + job["interval"] * 60 if job["enabled"] else None
                self.active = self.process = None
                self.save()

    def stop(self):
        with self.lock:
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

    def loop(self):
        while not self.stop_event.wait(3):
            with self.lock:
                if self.active:
                    continue
                due = [j for j in self.jobs.values() if j["enabled"] and j.get("next_run") and j["next_run"] <= time.time()]
                if due:
                    job = min(due, key=lambda x: x["next_run"])
                    try:
                        self.start(job["id"], "run")
                    except ValueError:
                        job.update(enabled=False, status="error", next_run=None)
                        self.save()

    def snapshot(self):
        with self.lock:
            return dict(jobs=[dict(j) for j in self.jobs.values()], remotes=self.remotes(), active=self.active, roots=[str(r) for r in ROOTS])

    def tail(self, ident):
        with self.lock:
            self.get(ident)
        p = log_path(ident)
        if not p.exists():
            return ""
        with p.open("rb") as f:
            f.seek(max(0, p.stat().st_size - 100_000))
            return f.read().decode("utf-8", errors="replace")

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
            elif path in ("/app.js", "/style.css"):
                self.send(200, (WEB/path[1:]).read_bytes(), "text/javascript; charset=utf-8" if path.endswith(".js") else "text/css; charset=utf-8")
            elif path == "/api/state":
                self.send(200, self.server.ctrl.snapshot())
            elif path == "/api/log":
                self.send(200, {"text": self.server.ctrl.tail(query.get("id", [""])[0])})
            elif path == "/api/dirs":
                self.send(200, self.server.ctrl.list_dirs(query.get("path", [""])[0]))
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
            if path == "/api/drive": c.add_drive(data)
            elif path == "/api/import": c.import_config(data.get("config", ""))
            elif path == "/api/remove_remote": c.remove_remote(data.get("name"))
            elif path == "/api/job": c.put_job(data)
            elif path == "/api/delete_job": c.delete_job(data.get("id"))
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
