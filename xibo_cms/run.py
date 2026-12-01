#!/usr/bin/env python3
"""Home Assistant configuration shim for the pinned upstream Xibo CMS image."""
import json
import os
from pathlib import Path
import sys

OPTIONS = Path("/data/options.json")
VOLUME_ROOT = Path("/data/xibo")


def main():
    try:
        opts = json.loads(OPTIONS.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        print(f"[Xibo CMS] Unable to read Home Assistant settings: {err}", file=sys.stderr)
        return 1
    if not isinstance(opts, dict):
        print("[Xibo CMS] Settings must be a JSON object", file=sys.stderr)
        return 1
    required = ("mysql_host", "mysql_database", "mysql_user", "mysql_password", "xmr_host")
    missing = [key for key in required if not str(opts.get(key, "")).strip()]
    if missing:
        print("[Xibo CMS] Configure required fields: " + ", ".join(missing), file=sys.stderr)
        return 1

    for folder in ("library", "backup", "custom", "userscripts", "ca-certs"):
        p = VOLUME_ROOT / folder
        p.mkdir(parents=True, exist_ok=True)
        os.chown(p, 33, 33)  # upstream www-data account

    mapping = {
        "MYSQL_HOST": str(opts["mysql_host"]).strip(),
        "MYSQL_PORT": str(opts.get("mysql_port", 3306)),
        "MYSQL_DATABASE": str(opts["mysql_database"]).strip(),
        "MYSQL_USER": str(opts["mysql_user"]).strip(),
        "MYSQL_PASSWORD": str(opts["mysql_password"]),
        "XMR_HOST": str(opts["xmr_host"]).strip(),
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
    print("[Xibo CMS] Starting upstream CMS with externally managed MySQL/XMR", flush=True)
    os.execv("/entrypoint.sh", ["/entrypoint.sh"])


if __name__ == "__main__":
    sys.exit(main())
