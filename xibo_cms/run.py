#!/usr/bin/env python3
"""Home Assistant configuration shim for the pinned upstream Xibo CMS image."""
import json
import os
from pathlib import Path
import sys
import signal
import subprocess
import time

OPTIONS = Path("/data/options.json")
VOLUME_ROOT = Path("/data/xibo")



def configure_pwa_embedding(value):
    """Allow only explicitly configured origins to frame the browser player."""
    from urllib.parse import urlsplit
    allowed = []
    for origin in str(value or "").split():
        if not origin.isascii() or any(ch.isspace() or ch in "\"'<>&\\" for ch in origin):
            raise ValueError("Invalid browser player frame origin")
        parsed = urlsplit(origin)
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError("Invalid browser player port") from exc
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment
                or port == 0):
            raise ValueError("Specify only HTTP(S) origins without path, query or login")
        allowed.append(origin.rstrip("/"))
    policy = "frame-ancestors 'self'" + (" " + " ".join(allowed) if allowed else "")
    content = (
        "<IfModule mod_headers.c>\n"
        "  Header always unset X-Frame-Options\n"
        f'  Header always set Content-Security-Policy "{policy}"\n'
        "</IfModule>\n"
    )
    player_dir = Path("/var/www/cms/web/player/pwa")
    if not (player_dir / "index.html").is_file():
        raise ValueError("Bundled Xibo browser player files are missing")
    (player_dir / ".htaccess").write_text(content, encoding="utf-8")


def main():
    try:
        opts = json.loads(OPTIONS.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        print(f"[Xibo CMS] Unable to read Home Assistant settings: {err}", file=sys.stderr)
        return 1
    if not isinstance(opts, dict):
        print("[Xibo CMS] Settings must be a JSON object", file=sys.stderr)
        return 1
    required = ("mysql_host", "mysql_database", "mysql_user", "mysql_password")
    missing = [key for key in required if not str(opts.get(key, "")).strip()]
    if missing:
        print("[Xibo CMS] Configure required fields: " + ", ".join(missing), file=sys.stderr)
        return 1

    for folder in ("library", "backup", "custom", "userscripts", "ca-certs"):
        p = VOLUME_ROOT / folder
        p.mkdir(parents=True, exist_ok=True)
        os.chown(p, 33, 33)  # upstream www-data account

    # Upstream chown -R does not traverse our library symlink.
    # Repair the real persistent tree without following nested symlinks.
    try:
        library = VOLUME_ROOT / "library"
        (library / "temp").mkdir(exist_ok=True)
        for root, dirs, files in os.walk(library, followlinks=False):
            for path in [Path(root), *(Path(root) / name for name in files)]:
                if path.is_symlink():
                    continue
                os.chown(path, 33, 33)
                path.chmod(path.stat().st_mode | (0o700 if path.is_dir() else 0o600))
        subprocess.run(["runuser", "-u", "www-data", "--", "python3", "-c",
                        "import tempfile; f=tempfile.TemporaryFile(dir='/var/www/cms/library/temp'); f.write(b'test'); f.close()"],
                       check=True)
    except (OSError, subprocess.CalledProcessError) as err:
        print(f"[Xibo CMS] Library write check failed: {err}", file=sys.stderr)
        return 1

    mapping = {
        "MYSQL_HOST": str(opts["mysql_host"]).strip(),
        "MYSQL_PORT": str(opts.get("mysql_port", 3306)),
        "MYSQL_DATABASE": str(opts["mysql_database"]).strip(),
        "MYSQL_USER": str(opts["mysql_user"]).strip(),
        "MYSQL_PASSWORD": str(opts["mysql_password"]),
        "XMR_HOST": "127.0.0.1",
        "CMS_USE_MEMCACHED": "false",
        "CMS_USAGE_REPORT": "true" if opts.get("usage_report", False) else "false",
        "CMS_SMTP_SERVER": str(opts.get("smtp_server") or "localhost:25"),
        "CMS_SMTP_USERNAME": str(opts.get("smtp_username") or ""),
        "CMS_SMTP_PASSWORD": str(opts.get("smtp_password") or ""),
        "CMS_SMTP_USE_TLS": "YES" if opts.get("smtp_use_tls", True) else "NO",
        "CMS_SMTP_USE_STARTTLS": "YES" if opts.get("smtp_use_starttls", True) else "NO",
        "MYSQL_BACKUP_ENABLED": "false",
    }
    if opts.get("quick_chart_url"):
        mapping["CMS_QUICK_CHART_URL"] = str(opts["quick_chart_url"]).strip()
    os.environ.update(mapping)
    try:
        configure_pwa_embedding(opts.get("pwa_frame_origins", ""))
    except ValueError as err:
        print(f"[Xibo CMS] Browser player setup: {err}", file=sys.stderr)
        return 1
    print("[Xibo CMS] Starting bundled XMR and CMS with external MySQL", flush=True)
    return supervise()


def supervise():
    children = []
    stopping = False

    def stop(signum, frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        children.append(subprocess.Popen(["/usr/local/bin/xmr-entrypoint.sh"], start_new_session=True))
        cache = VOLUME_ROOT / "player-cache"
        cache.mkdir(exist_ok=True)
        os.chown(cache, 33, 33)
        children.append(subprocess.Popen(["runuser", "-u", "www-data", "--", "/usr/local/bin/node", "/opt/xibo-player/player-proxy.mjs"], start_new_session=True))
        children.append(subprocess.Popen(["/entrypoint.sh"], start_new_session=True))
        while not stopping:
            for child in children:
                if child.poll() is not None:
                    print("[Xibo] A required service exited", file=sys.stderr, flush=True)
                    return child.returncode or 1
            time.sleep(0.5)
        return 0
    finally:
        for child in children:
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for child in children:
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()


if __name__ == "__main__":
    sys.exit(main())
