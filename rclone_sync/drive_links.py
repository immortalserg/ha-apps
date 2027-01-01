"""Read-only Google Workspace projections for local Windows/Linux browsers."""
import hashlib
import html
import os
import posixpath
from pathlib import Path
from urllib.parse import quote

from drive_policy import FILE_ID, valid_relative

# Reserved for links, including existing Insync/Drive Desktop pointers.
LINK_SUFFIXES = (".google.html", ".gdsheet", ".gddoc", ".gdslide", ".gdslides",
                 ".gddraw", ".gsheet", ".gdoc", ".gslides", ".gdraw", ".gform")

def is_link_mode(job):
    return job.get("google_docs", "export") == "links"

def native_entries(full, visible):
    """Distinguish native Google documents from real Office/HTML by object ID."""
    regular = {(e.get("Path"), e.get("ID")) for e in visible if not e.get("IsDir")}
    result = []
    for e in full:
        path, ident = e.get("Path"), e.get("ID")
        if e.get("IsDir") or not valid_relative(path) or not isinstance(ident, str):
            continue
        if not all(FILE_ID.fullmatch(part) for part in ident.split("\t")) or len(ident.split("\t")) > 2:
            continue
        if (path, ident) not in regular:
            result.append(e)
    return result

def safe_path(root, relative):
    if not valid_relative(relative):
        raise ValueError("Invalid local link path.")
    root = Path(root)
    p = root.joinpath(*relative.split("/"))
    if root.resolve() != root or p.resolve() != p or not p.is_relative_to(root):
        raise ValueError("Google-ссылка находится за пределами каталога или за символической ссылкой.")
    return p

def link_bytes(ident, title):
    # A universal Google Drive redirect opens the corresponding native editor.
    # No account data, scripts, tokens or local file paths are embedded.
    url = "https://drive.google.com/open?id=" + quote(ident, safe="")
    u, t = html.escape(url, quote=True), html.escape(title, quote=True)
    return (f'<!doctype html>\n<html lang="ru"><head><meta charset="utf-8">'
            f'<title>{t}</title><meta http-equiv="refresh" content="0;url={u}"></head>'
            f'<body><p><a href="{u}">Открыть в Google Drive: {t}</a></p></body></html>\n').encode("utf-8")

def digest(data):
    return hashlib.sha256(data).hexdigest()

def existing_digest(path):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 65536:
        return None
    with path.open("rb") as f:
        return digest(f.read(65537))

def in_scope(path, job):
    if not valid_relative(path) or (job.get("scope") == "files" and "/" in path):
        return False
    return not any(path == e or (e.endswith("/") and path.startswith(e))
                   for e in [*job.get("exclusions", []), *job.get("blocked_files", [])])

def build_plan(root, entries, job):
    """Preserve unrelated files and assign stable unique link names."""
    root = Path(root)
    old = job.get("doc_links", {})
    reserved = set()
    plan = {}
    for entry in sorted(entries, key=lambda e: (e["Path"].casefold(), e["ID"])):
        path, rawid = entry["Path"], entry["ID"]
        # rclone's link.html export view gives a virtual file name; a normal
        # Google file named *.link.html is not in the native-only difference.
        if not path.endswith(".link.html"):
            continue
        stem = path[:-len(".link.html")]
        if not in_scope(path, job) or not in_scope(stem + ".google.html", job):
            continue
        # Handle rclone's shortcut ID pair: target ID first, shortcut ID last.
        ident = rawid.split("\t")[0]
        key = rawid + "@" + path
        payload = link_bytes(ident, posixpath.basename(stem))
        h = digest(payload)
        for n in range(10000):
            candidate = stem + (f" ({n})" if n else "") + ".google.html"
            if candidate.casefold() in reserved or not in_scope(candidate, job):
                continue
            try:
                local = safe_path(root, candidate)
            except ValueError:
                # A symlink/unsafe directory is never a valid write target.
                raise
            if local.exists() and existing_digest(local) != h:
                continue
            reserved.add(candidate.casefold())
            plan[key] = {"path": candidate, "hash": h, "bytes": payload,
                         "owned": not local.exists() or any(v.get("path") == candidate and v.get("hash") == h and v.get("owned") for v in old.values())}
            break
        else:
            raise ValueError("Не удалось подобрать имя для ссылки Google Drive.")
    return plan

def apply_plan(root, plan, job, log, prune=True):
    """Only create new files or reuse identical ones; never overwrite a local file."""
    root = Path(root)
    old = job.get("doc_links", {})
    result = {}
    for key, entry in plan.items():
        local = safe_path(root, entry["path"])
        local.parent.mkdir(parents=True, exist_ok=True)
        local = safe_path(root, entry["path"])
        if local.exists():
            if existing_digest(local) != entry["hash"]:
                raise ValueError("Локальная ссылка изменилась во время синхронизации: " + entry["path"])
        else:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            with os.fdopen(os.open(local, flags, 0o644), "wb") as stream:
                stream.write(entry["bytes"])
            entry["owned"] = True
            log("Создана Google-ссылка: " + entry["path"])
        result[key] = {k: entry[k] for k in ("path", "hash", "owned")}
    current_paths = {v["path"] for v in result.values()}
    # A locally deleted link is regenerated on the next run. A deleted/renamed
    # cloud document can remove only a pointer this app created and left intact.
    if prune and job["mode"] != "copy":
        for key, entry in old.items():
            if entry.get("path") in current_paths or not entry.get("owned") or not in_scope(entry.get("path"), job):
                continue
            try:
                path = safe_path(root, entry["path"])
                if existing_digest(path) == entry.get("hash") and path.exists():
                    path.unlink()
                    log("Удалена устаревшая локальная Google-ссылка: " + entry["path"])
            except (OSError, ValueError):
                log("Старая ссылка сохранена: " + str(entry.get("path")))
    else:
        for key, entry in old.items():
            if key not in result and entry.get("path") not in current_paths:
                result[key] = entry
    return result
