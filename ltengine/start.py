import json
import os
import time
import urllib.request
from download import download_model
from pathlib import Path

options = json.loads(Path("/data/options.json").read_text())
Path("/data/models").mkdir(parents=True, exist_ok=True)
args = ["ltengine", "--host", "0.0.0.0", "--port", "5050", "--cpu", "-m", "gemma3-4b" if options["model"] == "letz-mt-gemma2-2b" else options["model"], "--char-limit", str(options["char_limit"])]
file = options.get("model_file", "").strip()
if file:
    path = Path("/share/ltengine") / file
    if Path(file).name != file or path.suffix != ".gguf" or not path.is_file():
        raise SystemExit("Place a GGUF file in /share/ltengine and specify its filename")
    args += ["--model-file", str(path)]
if options.get("api_key"):
    args += ["--api-key", options["api_key"]]
print("Starting LTEngine CPU; model:", file or options["model"], flush=True)
if not file:
    args += ["--model-file", str(download_model(options["model"]))]
os.execvp(args[0], args)
