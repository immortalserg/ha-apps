"""Read-only change detectors. Transfers remain exclusively in the controller."""
import csv
import ctypes
import hashlib
import json
import os
import struct
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

# Linux inotify events. No IN_ACCESS/IN_OPEN/IN_CLOSE_NOWRITE: reading a
# file during rclone's comparison must not itself trigger synchronization.
CLOSE_WRITE = 0x00000008
ATTRIB = 0x00000004
MOVED_FROM = 0x00000040
MOVED_TO = 0x00000080
CREATE = 0x00000100
DELETE = 0x00000200
DELETE_SELF = 0x00000400
MOVE_SELF = 0x00000800
OVERFLOW = 0x00004000
IGNORED = 0x00008000
ISDIR = 0x40000000
MASK = CLOSE_WRITE | ATTRIB | MOVED_FROM | MOVED_TO | CREATE | DELETE | DELETE_SELF | MOVE_SELF
EVENT = struct.Struct("iIII")

def remote_fingerprint(stream, ignore_marker=False):
    """Order-independent digest of listing metadata, without downloading files."""
    total = count = 0
    try:
        # rclone's CSV writer quotes paths which contain separators or newlines.
        for row in csv.reader(stream, strict=True):
            if len(row) != 4 or not row[0]:
                raise ValueError("Invalid cloud listing.")
            path, size, modified, ident = row
            if ignore_marker and path == "RCLONE_TEST":
                continue
            record = [path] if path.endswith("/") else [path, size, modified, ident]
            total = (total + int.from_bytes(hashlib.sha256(
                json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode()).digest(), "big")) % (1 << 256)
            count += 1
    except csv.Error:
        raise ValueError("Invalid cloud listing.") from None
    return count, total

def check_root(root):
    # A configured local root is canonical; don't follow a substituted symlink.
    p = Path(root)
    if not p.is_dir() or p.resolve() != p:
        raise OSError("Local directory unavailable.")

def is_excluded(root, path, is_dir, exclusions):
    relative = os.path.relpath(path, root).replace(os.sep, "/")
    for item in exclusions:
        if item.endswith("/"):
            if (is_dir and relative == item[:-1]) or relative.startswith(item):
                return True
        elif not is_dir and relative == item:
            return True
    return False

def directories(root, files_only, exclusions=()):
    check_root(root)
    yield root
    if not files_only:
        def fail(exc):
            raise exc
        for parent, dirs, _ in os.walk(root, followlinks=False, onerror=fail):
            dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(parent, d)) and not is_excluded(root, os.path.join(parent, d), True, exclusions)]
            for d in dirs:
                yield os.path.join(parent, d)

class LocalWatch:
    """One bounded-scope inotify descriptor; rebuild when directory topology changes."""
    def __init__(self, root, files_only, ignore_marker, exclusions=()):
        self.root, self.files_only, self.ignore_marker = root, files_only, ignore_marker
        self.exclusions = tuple(exclusions)
        self.wds = {}
        self.lib = ctypes.CDLL(None, use_errno=True)
        self.lib.inotify_init1.argtypes = [ctypes.c_int]
        self.lib.inotify_init1.restype = ctypes.c_int
        self.lib.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        self.lib.inotify_add_watch.restype = ctypes.c_int
        self.fd = -1
        self.rebuild()

    def close(self):
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    def rebuild(self):
        self.close()
        fd = self.lib.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if fd < 0:
            raise OSError(ctypes.get_errno(), "inotify unavailable")
        self.fd = fd
        try:
            self.wds.clear()
            for d in directories(self.root, self.files_only, self.exclusions):
                # IN_ONLYDIR | IN_DONT_FOLLOW
                wd = self.lib.inotify_add_watch(fd, os.fsencode(d), MASK | 0x01000000 | 0x02000000)
                if wd < 0:
                    raise OSError(ctypes.get_errno(), "inotify watch failed")
                self.wds[wd] = d
        except Exception:
            self.close()
            raise

    def poll(self):
        changed = rebuild = False
        # Bound each drain; remaining events are processed on the next tick.
        for _ in range(32):
            try:
                data = os.read(self.fd, 65536)
            except BlockingIOError:
                break
            if not data:
                break
            offset = 0
            while offset < len(data):
                wd, mask, _, length = EVENT.unpack_from(data, offset)
                offset += EVENT.size
                name = data[offset:offset+length].split(b"\0", 1)[0]
                offset += length
                if mask & (OVERFLOW | DELETE_SELF | MOVE_SELF | IGNORED):
                    changed = rebuild = True
                    continue
                if name and is_excluded(self.root, os.path.join(self.wds.get(wd, self.root), os.fsdecode(name)), bool(mask & ISDIR), self.exclusions):
                    continue
                if mask & ISDIR:
                    if not self.files_only and mask & (CREATE | DELETE | MOVED_FROM | MOVED_TO):
                        changed = rebuild = True
                    continue
                if self.ignore_marker and name == b"RCLONE_TEST":
                    continue
                # A regular newly-created file may still be open for writing.
                # CLOSE_WRITE (or a rename into the folder) is the useful signal.
                if mask & (CLOSE_WRITE | MOVED_FROM | MOVED_TO | DELETE | ATTRIB):
                    changed = True
        if rebuild:
            self.rebuild()
        return changed

def network_mount(root):
    """Network filesystems may not deliver notifications for remote writers."""
    best = (0, "")
    try:
        for line in Path("/proc/self/mountinfo").read_text().splitlines():
            left, right = line.split(" - ", 1)
            mount = left.split()[4].replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\")
            if root == mount or root.startswith(mount.rstrip("/") + "/"):
                if len(mount) >= best[0]:
                    best = (len(mount), right.split()[0])
    except (OSError, ValueError, IndexError):
        return False
    return best[1] in {"cifs", "smb3", "nfs", "nfs4", "9p", "ceph", "glusterfs"} or best[1].startswith("fuse.")

class PollingWatch:
    """Metadata-only fallback for network mounts or an exhausted inotify limit."""
    def __init__(self, root, files_only, ignore_marker, interval=30, exclusions=()):
        self.root, self.files_only, self.ignore_marker = root, files_only, ignore_marker
        self.exclusions = tuple(exclusions)
        self.interval = interval
        self.signature = self.scan()
        self.next = time.monotonic() + interval

    def close(self):
        pass

    def scan(self):
        h = hashlib.sha256()
        for d in sorted(directories(self.root, self.files_only, self.exclusions)):
            with os.scandir(d) as entries:
                for e in sorted(entries, key=lambda x: x.name):
                    if e.is_symlink() or (self.ignore_marker and e.name == "RCLONE_TEST") or is_excluded(self.root, e.path, e.is_dir(follow_symlinks=False), self.exclusions):
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if self.files_only:
                            continue
                        # Directory metadata is noisy; name alone detects empty folders.
                        values = ("dir", e.path)
                    elif e.is_file(follow_symlinks=False):
                        s = e.stat(follow_symlinks=False)
                        values = ("file", e.path, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_ino)
                    else:
                        continue
                    h.update(json.dumps(values, ensure_ascii=True).encode())
        return h.digest()

    def poll(self):
        now = time.monotonic()
        if now < self.next:
            return False
        current = self.scan()
        changed = current != self.signature
        self.signature, self.next = current, now + self.interval
        return changed

def make_local_watch(root, files_only, ignore_marker, exclusions=()):
    if not network_mount(root):
        try:
            return LocalWatch(root, files_only, ignore_marker, exclusions), "inotify"
        except (OSError, AttributeError):
            pass
    return PollingWatch(root, files_only, ignore_marker, exclusions=exclusions), "poll"

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward an OAuth bearer token across redirects.
        return None

class DriveError(Exception):
    def __init__(self, status=0):
        self.status = status
        super().__init__("Google Drive change API unavailable")

def drive_get(access_token, path, params):
    """Fixed Google HTTPS endpoints only; don't expose response bodies or tokens."""
    if path not in ("changes", "changes/startPageToken"):
        raise ValueError("Invalid Drive endpoint.")
    url = "https://www.googleapis.com/drive/v3/" + path + "?" + urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + access_token, "Accept": "application/json"})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=12) as res:
            data = json.loads(res.read(2_000_000))
        if not isinstance(data, dict):
            raise ValueError()
        return data
    except urllib.error.HTTPError as ex:
        raise DriveError(ex.code) from None
    except (OSError, ValueError, TypeError):
        raise DriveError() from None

def drive_changes(access_token, cursor, drive_id="", seen=None):
    """Read a bounded batch of change pages. Never advance on a failed request."""
    common = {"supportsAllDrives": "true"}
    if drive_id:
        common["driveId"] = drive_id
    if cursor is None:
        data = drive_get(access_token, "changes/startPageToken", common)
        token = data.get("startPageToken")
        if not isinstance(token, str) or not token:
            raise DriveError()
        # At startup the old history is unknown: request one safe reconciliation.
        if seen is not None:
            seen.clear()
        return token, True
    changed = False
    updated = dict(seen or {})
    for _ in range(5):
        data = drive_get(access_token, "changes", {**common, "pageToken": cursor,
                         "includeItemsFromAllDrives": "true", "includeRemoved": "true",
                         "pageSize": 1000, "fields": "nextPageToken,newStartPageToken,changes(fileId,removed,file(name,parents,mimeType,modifiedTime,md5Checksum,size,trashed,shortcutDetails(targetId,targetMimeType)))"})
        if not isinstance(data.get("changes", []), list):
            raise DriveError()
        for change in data.get("changes", []):
            if not isinstance(change, dict):
                raise DriveError()
            file_id, file = change.get("fileId"), change.get("file")
            if not isinstance(file_id, str) or (not isinstance(file, dict) and not change.get("removed")):
                # Unknown changes must not be silently dropped.
                changed = True
                continue
            # Repeated notifications about the same unchanged file (for example
            # viewing it) need not trigger another rclone run. Never compare
            # content here; only the metadata supplied by the change feed.
            signature = hashlib.sha256(json.dumps([bool(change.get("removed")), file], sort_keys=True).encode()).hexdigest()
            if updated.get(file_id) != signature:
                changed = True
            updated.pop(file_id, None)
            updated[file_id] = signature
            if len(updated) > 10000:
                updated.pop(next(iter(updated)))
        next_page = data.get("nextPageToken")
        token = next_page or data.get("newStartPageToken")
        if not isinstance(token, str) or not token or (next_page and token == cursor):
            raise DriveError()
        cursor = token
        if not next_page:
            break
    if seen is not None:
        seen.clear()
        seen.update(updated)
    return cursor, changed
