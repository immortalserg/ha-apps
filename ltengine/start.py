import json
import os
import time
import signal
import subprocess
import urllib.request
from pathlib import Path

options = json.loads(Path("/data/options.json").read_text())
Path("/data/models").mkdir(parents=True, exist_ok=True)
args = ["ltengine", "--host", "0.0.0.0", "--port", "5050", "--cpu", "-m", options["model"], "--char-limit", str(options["char_limit"])]
file = options.get("model_file", "").strip()
if file:
    path = Path("/share/ltengine") / file
    if Path(file).name != file or path.suffix != ".gguf" or not path.is_file():
        raise SystemExit("Place a GGUF file in /share/ltengine and specify its filename")
    args += ["--model-file", str(path)]
if options.get("api_key"):
    args += ["--api-key", options["api_key"]]
print("Starting LTEngine CPU; model:", file or options["model"], flush=True)
if file:
    os.execvp(args[0], args)

models = {
    "gemma3-1b": ("libretranslate/gemma3", "gemma-3-1b-it-q4_0.gguf"),
    "gemma3-4b": ("libretranslate/gemma3", "gemma-3-4b-it-q4_0.gguf"),
    "gemma3-12b": ("libretranslate/gemma3", "gemma-3-12b-it-q4_0.gguf"),
    "gemma3-27b": ("libretranslate/gemma3", "gemma-3-27b-it-q4_0.gguf"),
    "gemma4-e4b": ("bartowski/google_gemma-4-E4B-it-GGUF", "google_gemma-4-E4B-it-Q4_0.gguf"),
}
tmp = Path("/data/models/hub/tmp")
def sizes():
    result = {}
    for p in tmp.glob("*"):
        try:
            if p.is_file():
                result[p] = p.stat().st_size
        except FileNotFoundError:
            pass
    return result

# Existing abandoned files are excluded, never automatically deleted.
previous = sizes()
child = subprocess.Popen(args)
def stop(signum, frame):
    if child.poll() is None:
        child.send_signal(signum)
signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)
total = None
try:
    repo, filename = models[options["model"]]
    request = urllib.request.Request(
        f"https://huggingface.co/{repo}/resolve/main/{filename}", method="HEAD")
    with urllib.request.urlopen(request, timeout=5) as response:
        total = int(response.headers.get("Content-Length", "0")) or None
except Exception:
    print("Model size unavailable; reporting downloaded bytes only", flush=True)
active = set()
last = time.monotonic()
while child.poll() is None:
    time.sleep(5)
    current = sizes()
    now = time.monotonic()
    changed = {p for p, n in current.items() if n > previous.get(p, 0)}
    active.update(changed)
    for p in sorted(active & current.keys()):
        n = current[p]
        speed = max(0, n - previous.get(p, 0)) / max(now - last, 0.001)
        percent = f" / {total:,} bytes ({100*n/total:.1f}%)" if total and n <= total else ""
        print(f"Model download: {p.name}: {n:,} bytes{percent}; {speed/1048576:.2f} MiB/s", flush=True)
    if active and not (active & current.keys()):
        print("Temporary download file closed; waiting for model initialization", flush=True)
        active.clear()
    previous, last = current, now
raise SystemExit(child.wait())
