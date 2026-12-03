"""`sfsetup ollama-preload`: the sf-ollama ExecStartPost. Waits for our Ollama (127.0.0.1:11535),
then loads the live model once. OLLAMA_KEEP_ALIVE=-1 on the unit keeps it resident, so the
request sends no keep_alive and no prompt (contract section 5). Never contacts port 11434.

The live model comes from the app's config/models.json, with config/models.box.json laid over it
on every box-like profile (SF_PROFILE box or laptop8g; the env file always sets it), and SF_MODELS_JSON
honoured, the same order controller/ollama_client.py and the governor use.
Local calls never go through a proxy.
"""
import json
import os
import time
import urllib.request

DEFAULT_URL = "http://127.0.0.1:11535"
BOX_LIKE = ("box", "laptop8g")
_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # 127.0.0.1 only, never via a proxy


def ollama_url():
    url = os.environ.get("SF_OLLAMA_URL")
    if not url and os.environ.get("OLLAMA_HOST"):
        host = os.environ["OLLAMA_HOST"]
        url = host if host.startswith("http") else "http://" + host
    return (url or DEFAULT_URL).rstrip("/")


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def live_model(app_dir, profile=None, models_json=None):
    base_path = models_json or os.path.join(app_dir, "config", "models.json")
    data = _read_json(base_path) or {}
    if (profile or "").strip().lower() in BOX_LIKE:
        over = _read_json(os.path.join(os.path.dirname(base_path), "models.box.json")) or {}
        data.update(over)
    return data.get("live_model")


def main(sf_home, model=None, wait_s=60):
    url = ollama_url()
    if ":11434" in url:
        print("ollama-preload: refusing to touch port 11434 (that Ollama is not ours).")
        return 2
    app = os.path.join(sf_home, "app", "current")
    model = model or live_model(app, os.environ.get("SF_PROFILE"), os.environ.get("SF_MODELS_JSON"))
    if not model:
        print("ollama-preload: no live_model in the app's config/models.json; nothing to preload.")
        return 0
    deadline = time.time() + wait_s
    while True:
        try:
            with _NO_PROXY.open(url + "/api/version", timeout=3):
                break
        except Exception:  # noqa: BLE001
            if time.time() > deadline:
                print("ollama-preload: Ollama did not answer at %s within %d s." % (url, wait_s))
                return 1
            time.sleep(1)
    body = json.dumps({"model": model}).encode()
    req = urllib.request.Request(url + "/api/generate", data=body, headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with _NO_PROXY.open(req, timeout=300) as r:
            r.read()
    except Exception as exc:  # noqa: BLE001
        print("ollama-preload: loading %s failed (%s)." % (model, type(exc).__name__))
        return 1
    print("ollama-preload: %s loaded in %.1f s" % (model, time.time() - t0))
    return 0
