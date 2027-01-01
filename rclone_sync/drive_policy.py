"""Google Drive duplicate handling: metadata-only rename, never copy or delete."""
import json
import posixpath
import re
import urllib.error
import urllib.request
from urllib.parse import urlencode

from auto_sync import NoRedirect, DriveError

FILE_ID = re.compile(r"[A-Za-z0-9_-]{1,256}\Z")
BLOCK_REASONS = (
    "cannotdownloadabusivefile", "identified as malware or spam",
    "downloadrestricted", "downloadrestrictedforrevision",
    "cannotdownloadfile", "filenotdownloadable", "download_restricted",
    "download is restricted", "download is prohibited", "not allowed to download",
    "file cannot be downloaded due to",
)

def valid_relative(path):
    return (isinstance(path, str) and 0 < len(path) <= 1024
            and not any(ord(c) < 32 or ord(c) == 127 for c in path)
            and not any(p in ("", ".", "..") or "\\" in p for p in path.split("/")))

def policy_denial(message):
    return isinstance(message, str) and any(reason in message.casefold() for reason in BLOCK_REASONS)

def blocked_object(event):
    """Only explicit per-file policy denials, not generic 403/permissions/quota."""
    if event.get("level") not in ("error", "critical"):
        return None
    path = event.get("object")
    msg = event.get("msg", "").casefold()
    if (valid_relative(path) and path.rsplit("/", 1)[-1] != "RCLONE_TEST"
            and policy_denial(msg)
            and any(word in msg for word in ("download", "failed to open", "failed to copy"))):
        return path
    return None

def eligible(path, job):
    if not valid_relative(path) or (job.get("scope") == "files" and "/" in path):
        return False
    return not any(path == e or (e.endswith("/") and path.startswith(e))
                   for e in [*job.get("exclusions", []), *job.get("blocked_files", []), *job.get("doc_protected", [])])

def duplicate_groups(entries, job):
    """Only unambiguous files; never merge/rename directories or follow shortcuts."""
    files, dirs = {}, {}
    for entry in entries:
        path = entry.get("Path")
        if not valid_relative(path):
            continue
        if entry.get("IsDir"):
            dirs[path] = dirs.get(path, 0) + 1
        else:
            files.setdefault(path, []).append(entry)
    result = []
    for path, group in sorted(files.items()):
        if len(group) < 2 or not eligible(path, job):
            continue
        parents = path.split("/")[:-1]
        if path in dirs or any(dirs.get("/".join(parents[:i]), 0) > 1 for i in range(1, len(parents)+1)):
            continue
        ids = [e.get("ID") for e in group]
        if any(not isinstance(i, str) or not FILE_ID.fullmatch(i) for i in ids) or len(set(ids)) != len(ids):
            continue
        if path.rsplit("/", 1)[-1] == "RCLONE_TEST":
            continue
        result.append((path, sorted(group, key=lambda e: e["ID"])))
    return result

def request(token, ident=None, name=None, query=None):
    if ident is not None and not FILE_ID.fullmatch(ident):
        raise ValueError("Invalid Drive object ID.")
    params = {"supportsAllDrives": "true", **(query or {})}
    url = "https://www.googleapis.com/drive/v3/files" + ("/" + ident if ident else "") + "?" + urlencode(params)
    body = json.dumps({"name": name}, ensure_ascii=False).encode() if name is not None else None
    req = urllib.request.Request(url, data=body, method="PATCH" if body else "GET",
        headers={"Authorization": "Bearer " + token, "Accept": "application/json", "Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=15) as res:
            data = json.loads(res.read(2_000_000))
        if not isinstance(data, dict):
            raise ValueError()
        return data
    except urllib.error.HTTPError as ex:
        raise DriveError(ex.code) from None
    except (OSError, ValueError, TypeError):
        raise DriveError() from None

def metadata(token, ident):
    return request(token, ident, query={"fields": "id,name,parents,mimeType,trashed,capabilities(canRename)"})

def raw_name_taken(token, parent, name, shared_drive=""):
    if not FILE_ID.fullmatch(parent):
        raise ValueError("Invalid Drive parent ID.")
    def quote(s):
        return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"
    params = {"q": quote(parent) + " in parents and name = " + quote(name) + " and trashed = false",
              "fields": "files(id),nextPageToken,incompleteSearch", "pageSize": 10,
              "includeItemsFromAllDrives": "true"}
    if shared_drive:
        params.update(corpora="drive", driveId=shared_drive)
    data = request(token, query=params)
    if data.get("incompleteSearch"):
        raise ValueError("Drive could not verify the proposed name.")
    return bool(data.get("files") or data.get("nextPageToken"))

def rename_group(path, group, token, reserved, job, dry_run, log, shared_drive="", cancelled=lambda:False):
    """Preserve each ID. Native Sheets/Docs retain their native MIME type."""
    folder, virtual = posixpath.split(path)
    stem, ext = (virtual[:-10], ".link.html") if virtual.endswith(".link.html") else posixpath.splitext(virtual)
    docs = []
    for entry in group:
        if cancelled():
            raise ValueError("Cancelled.")
        item = metadata(token, entry["ID"])
        raw = item.get("name")
        parents = item.get("parents")
        mime = item.get("mimeType", "")
        if (item.get("id") != entry["ID"] or item.get("trashed") or not isinstance(raw, str)
                or not isinstance(parents, list) or len(parents) != 1
                or not isinstance(parents[0], str) or not FILE_ID.fullmatch(parents[0])
                or mime in ("application/vnd.google-apps.folder", "application/vnd.google-apps.shortcut")):
            log("Дубликаты не переименованы: не удалось однозначно определить файл " + path)
            return
        if raw == virtual:
            export = ""
        elif mime.startswith("application/vnd.google-apps.") and ext and raw + ext == virtual:
            export = ext
        else:
            log("Дубликаты не переименованы: имя Google Drive отличается от пути rclone: " + path)
            return
        docs.append((item, export))
    if len({item["parents"][0] for item, _ in docs}) != 1:
        log("Дубликаты не переименованы: разные родительские папки: " + path)
        return
    # Prefer retaining a file that cannot be renamed; otherwise keep a stable ID.
    docs.sort(key=lambda t: (t[0].get("capabilities", {}).get("canRename") is True, t[0]["id"]))
    number = 1
    for item, export in docs[1:]:
        if item.get("capabilities", {}).get("canRename") is not True:
            log("Нет разрешения на переименование одного из дубликатов: " + path)
            continue
        while number <= 10000:
            candidate = f"{stem} ({number}){ext}"
            number += 1
            rel = posixpath.join(folder, candidate)
            if rel.casefold() in reserved or not eligible(rel, job):
                continue
            raw_new = candidate[:-len(export)] if export else candidate
            if raw_name_taken(token, item["parents"][0], raw_new, shared_drive):
                continue
            break
        else:
            raise ValueError("Не удалось подобрать свободное имя для дубликата.")
        if cancelled():
            raise ValueError("Cancelled.")
        if not dry_run:
            current = metadata(token, item["id"])
            if (current.get("name") != item["name"] or current.get("parents") != item["parents"]
                    or current.get("trashed") or current.get("capabilities", {}).get("canRename") is not True):
                raise ValueError("Облачный файл изменился во время проверки. Повторите запуск.")
            updated = request(token, item["id"], raw_new, {"fields": "id,name,parents"})
            if updated.get("id") != item["id"] or updated.get("name") != raw_new:
                raise ValueError("Google Drive не подтвердил переименование.")
        reserved.add(rel.casefold())
        log(("План переименования: " if dry_run else "Переименован дубликат: ") + path + " → " + rel)
