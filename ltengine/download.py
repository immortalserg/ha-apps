import hashlib
import json
import os
import re
import time
import urllib.request
from pathlib import Path

MODELS = {
    "letz-mt-gemma2-2b": ("mirix/etamin-Letz-MT-gemma2-2b-en-lb-GGUF", "etamin_Letz_MT_gemma2_2b_en_lb-Q8_0.gguf"),
    "gemma3-1b": ("libretranslate/gemma3", "gemma-3-1b-it-q4_0.gguf"),
    "gemma3-4b": ("libretranslate/gemma3", "gemma-3-4b-it-q4_0.gguf"),
    "gemma3-12b": ("libretranslate/gemma3", "gemma-3-12b-it-q4_0.gguf"),
    "gemma3-27b": ("libretranslate/gemma3", "gemma-3-27b-it-q4_0.gguf"),
    "gemma4-e4b": ("bartowski/google_gemma-4-E4B-it-GGUF", "google_gemma-4-E4B-it-Q4_0.gguf"),
}

def log(message):
    print(message, flush=True)

def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def download_model(model):
    repo, name = MODELS[model]
    root = Path("/data/models/downloads") / model
    root.mkdir(parents=True, exist_ok=True)
    final = root / name
    part = root / (name + ".part")
    meta = root / "metadata.json"
    if final.exists() and meta.exists():
        info = json.loads(meta.read_text())
        if final.stat().st_size == info["size"] and digest(final) == info["sha256"]:
            log(f"Using verified cached model: {final}")
            return final
        raise RuntimeError("Cached model failed integrity check; remove it before retrying")
    if meta.exists():
        info = json.loads(meta.read_text())
    else:
        for attempt in range(1, 21):
            try:
                url = f"https://huggingface.co/api/models/{repo}?blobs=true"
                with urllib.request.urlopen(url, timeout=30) as response:
                    data = json.load(response)
                entry = next(x for x in data["siblings"] if x["rfilename"] == name)
                info = {"size": entry["size"], "sha256": entry["lfs"]["sha256"], "revision": data["sha"]}
                if not re.fullmatch(r"[a-f0-9]{64}", info["sha256"]):
                    raise ValueError("Invalid SHA256")
                temp = meta.with_suffix(".tmp")
                temp.write_text(json.dumps(info))
                os.replace(temp, meta)
                break
            except Exception as exc:
                log(f"Metadata attempt {attempt}/20: {exc}")
                if attempt == 20:
                    raise
                time.sleep(5)
    total = info["size"]
    url = f"https://huggingface.co/{repo}/resolve/{info['revision']}/{name}"
    for attempt in range(1, 21):
        offset = part.stat().st_size if part.exists() else 0
        if offset > total:
            raise RuntimeError("Partial file larger than expected")
        if offset == total:
            break
        log(f"Downloading {name}: {offset:,}/{total:,} bytes ({100*offset/total:.2f}%), attempt {attempt}/20")
        try:
            headers = {"Accept-Encoding": "identity"}
            if offset:
                headers["Range"] = f"bytes={offset}-"
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
                if offset:
                    expected = f"bytes {offset}-{total-1}/{total}"
                    if response.status != 206 or response.headers.get("Content-Range") != expected:
                        raise RuntimeError("Server did not honor requested byte range")
                elif response.status != 200:
                    raise RuntimeError(f"Unexpected HTTP status {response.status}")
                last = time.monotonic()
                previous = offset
                with part.open("ab", buffering=0) as f:
                    while offset < total:
                        chunk = response.read1(min(1024*1024, total-offset))
                        if not chunk:
                            raise IOError("Connection ended before download completed")
                        f.write(chunk)
                        offset += len(chunk)
                        now = time.monotonic()
                        if now-last >= 5 or offset == total:
                            speed = (offset-previous)/max(now-last, 0.001)
                            eta = (total-offset)/speed if speed else 0
                            log(f"Model download: {offset:,}/{total:,} bytes ({100*offset/total:.2f}%) | {speed/1048576:.2f} MiB/s | ETA {eta:.0f}s")
                            last, previous = now, offset
                    os.fsync(f.fileno())
            break
        except Exception as exc:
            log(f"Download interrupted: {exc}; partial file retained")
            if attempt == 20:
                raise
            time.sleep(5)
    log("Verifying SHA-256...")
    if part.stat().st_size != total or digest(part) != info["sha256"]:
        raise RuntimeError("Model integrity check failed; partial file retained for inspection")
    os.replace(part, final)
    log(f"Model verified: {final}")
    return final
