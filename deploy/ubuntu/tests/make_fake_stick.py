#!/usr/bin/env python3
"""Build a fake SprintForge stick for setup tests. Nothing is downloaded: every payload file is
generated here and is tiny.

  python3 make_fake_stick.py <dir>                 3 files: a model split into 2 parts, a plain file, an app tar
  python3 make_fake_stick.py <dir> --full          plus stub tools (uv split into 2 parts), a wheelhouse (one wheel
                                                   split), an Ollama runtime and model, an avatar, clips, an upgrade
  python3 make_fake_stick.py <dir> --huge-gb 60    plus a sparse model of that size (the space-budget refusal)

The layout matches what build_usb.py writes: START-HERE.txt, setup.sh, probe.sh, probe.py at the root,
setup/sfsetup, setup/manifest.json, setup/SHA256SUMS and payload/. Like the real build, the unit
templates travel inside the app tar (deploy/ubuntu/systemd), not in setup/.
"""
import argparse
import hashlib
import io
import json
import os
import shutil
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
UBUNTU = os.path.dirname(HERE)
APP_VERSION = "2026.10.13-test"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def put(root, rel, data):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return {"path": rel, "size": len(data), "sha256": sha(data)}


def put_split(root, rel, data, parts=2):
    """Write data as rel.part000, rel.part001, ... (the whole file is NOT on the stick), like build_usb.py."""
    step = -(-len(data) // parts)
    entries = [put(root, "%s.part%03d" % (rel, i), data[i * step:(i + 1) * step]) for i in range(parts)]
    return {"path": rel, "size": len(data), "sha256": sha(data), "parts": entries}


def tar_bytes(entries, mode="w"):
    """entries: list of (name, bytes or None for a folder, file mode, symlink target or None)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as tf:
        for name, data, fmode, link in entries:
            info = tarfile.TarInfo(name)
            info.mtime = 1760000000
            if link is not None:
                info.type = tarfile.SYMTYPE
                info.linkname = link
                tf.addfile(info)
            elif data is None:
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tf.addfile(info)
            else:
                info.size = len(data)
                info.mode = fmode
                tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


STUB_SFCTL = b'''import sys
print("fake sfctl %s: OK" % " ".join(sys.argv[1:]))
'''
STUB_TLS = b'''import argparse, os
p = argparse.ArgumentParser()
p.add_argument("cmd", choices=["init", "leaf"])
a = p.parse_args()
d = os.environ["SF_TLS_DIR"]
os.makedirs(d, exist_ok=True)
if a.cmd == "init":
    open(os.path.join(d, "ca.crt"), "w").write("-----BEGIN CERTIFICATE-----\\nTUlJQmZha2VjZXJ0\\n-----END CERTIFICATE-----\\n")
    fd = os.open(os.path.join(d, "ca.key"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.write(fd, b"fake key")
    os.close(fd)
print("fake tls_ca %s" % a.cmd)
'''
STUB_PY = b"#!/bin/sh\nexec /usr/bin/python3 \"$@\"\n"
# uv stub: logs its calls (UV_STUB_LOG, else the cache), leaves something in the cache like the real uv,
# and makes a venv whose python is the system python3.
STUB_UV = b"""#!/bin/sh
log="${UV_STUB_LOG:-${UV_CACHE_DIR:-/tmp/uv-stub}/calls.log}"
mkdir -p "$(dirname "$log")"
echo "uv-stub $*" >> "$log"
if [ -n "${UV_CACHE_DIR:-}" ]; then mkdir -p "$UV_CACHE_DIR/archive-v0"; echo cached > "$UV_CACHE_DIR/archive-v0/entry"; fi
case "$1" in
  --version) echo 'uv 0.0.0-stub';;
  venv) mkdir -p "$4/bin"; ln -sf /usr/bin/python3 "$4/bin/python";;
esac
exit 0
"""
STUB_OLLAMA = b"#!/bin/sh\necho 'ollama version is 0.40.3-stub'\n"


def write_manifest(dest, manifest):
    """setup/manifest.json and setup/SHA256SUMS (the manifest's line), as build_usb.py writes them."""
    mtext = (json.dumps(manifest, indent=2) + "\n").encode()
    put(dest, "setup/manifest.json", mtext)
    with open(os.path.join(dest, "setup", "SHA256SUMS"), "w", newline="\n") as fh:
        fh.write("%s  setup/manifest.json\n" % sha(mtext))
    return manifest


def load_manifest(dest):
    with open(os.path.join(dest, "setup", "manifest.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)


def add_sparse_item(dest, size, item_id="model-huge", target="models/huge", tier="floor"):
    """A model whose one file has `size` bytes but takes no disk (sparse). Only PLAN looks at it: the sha256
    is a placeholder, so INSTALL would refuse it, which the budget tests never reach."""
    rel = "payload/models/huge/weights.bin"
    path = os.path.join(dest, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.truncate(size)
    m = load_manifest(dest)
    m["items"].append({"id": item_id, "kind": "model", "tier": tier, "target": target,
                       "files": [{"path": rel, "size": size, "sha256": "e" * 64}], "network_fallback": None})
    return write_manifest(dest, m)


def build(dest, full=False):
    if os.path.exists(dest):
        shutil.rmtree(dest)
    os.makedirs(dest)
    for name in ("START-HERE.txt", "setup.sh", "probe.sh", "probe.py"):
        shutil.copy2(os.path.join(UBUNTU, "stick", name), os.path.join(dest, name))
    shutil.copytree(os.path.join(UBUNTU, "sfsetup"), os.path.join(dest, "setup", "sfsetup"),
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    unit_entries = []
    for name in sorted(os.listdir(os.path.join(UBUNTU, "systemd"))):
        with open(os.path.join(UBUNTU, "systemd", name), "rb") as fh:
            unit_entries.append(("sprintforge-test/deploy/ubuntu/systemd/" + name, fh.read(), 0o644, None))

    items = []
    # 1) a model whose big file ships as two parts (the whole file is NOT on the stick)
    weights = bytes(range(256)) * 300 + b"tail"
    whole = put_split(dest, "payload/models/tiny/weights.bin", weights)
    cfg = put(dest, "payload/models/tiny/config.json", b'{"tiny": true}\n')
    items.append({"id": "model-tiny", "kind": "model", "tier": "floor", "target": "models/upstream/tiny",
                  "files": [whole, cfg], "network_fallback": None})
    # 2) the app tar
    app = tar_bytes([
        ("sprintforge-test", None, 0, None),
        ("sprintforge-test/controller/sfctl.py", STUB_SFCTL, 0o644, None),
        ("sprintforge-test/controller/tls_ca.py", STUB_TLS, 0o644, None),
        ("sprintforge-test/config/courses.json", b'{"courses": []}\n', 0o644, None),
        ("sprintforge-test/config/question-banks/sample.json", b'{"questions": []}\n', 0o644, None),
        ("sprintforge-test/upstream/src/server/app.py", b"print('stub backend')\n", 0o644, None),
        ("sprintforge-test/upstream/models", None, 0, None),
    ] + unit_entries)
    items.append({"id": "app", "kind": "app", "tier": "floor", "target": "app/" + APP_VERSION,
                  "files": [put(dest, "payload/app/sprintforge-%s.tar" % APP_VERSION, app)], "network_fallback": None})

    if full:
        pbs = tar_bytes([("python", None, 0, None), ("python/bin", None, 0, None),
                         ("python/bin/python3.11", STUB_PY, 0o755, None),
                         ("python/bin/python3", None, 0, "python3.11")], mode="w:gz")
        uv = tar_bytes([("uv-x86_64-unknown-linux-gnu/uv", STUB_UV, 0o755, None)], mode="w:gz")
        items.append({"id": "tool-python", "kind": "tool", "tier": "floor", "target": "tools/python",
                      "files": [put(dest, "payload/tools/python/cpython-3.11-install_only.tar.gz", pbs)],
                      "network_fallback": None})
        items.append({"id": "tool-uv", "kind": "tool", "tier": "floor", "target": "tools/uv",   # split: rejoined in tmp
                      "files": [put_split(dest, "payload/tools/uv/uv-x86_64-unknown-linux-gnu.tar.gz", uv)],
                      "network_fallback": None})
        whl = put(dest, "payload/wheels/gateway/tinypkg-1.0-py3-none-any.whl", b"PK fake wheel")
        big = put_split(dest, "payload/wheels/gateway/bigpkg-2.0-py3-none-any.whl", b"PK big fake wheel " * 50)
        lock = put(dest, "payload/wheels/gateway/requirements.txt", b"tinypkg==1.0\nbigpkg==2.0\n")
        items.append({"id": "wheels-gateway", "kind": "wheelhouse", "tier": "floor", "target": "venvs/gateway",
                      "files": [whl, big, lock], "network_fallback": {"index_url": "https://pypi.org/simple"}})
        oll = tar_bytes([("bin/ollama", STUB_OLLAMA, 0o755, None)], mode="w:gz")
        items.append({"id": "ollama-runtime", "kind": "ollama-runtime", "tier": "floor", "target": "ollama/0.40.3",
                      "files": [put(dest, "payload/ollama/runtime/ollama-linux-amd64.tar.gz", oll)],
                      "network_fallback": None})
        blob = b"fake gguf weights"
        bfile = put(dest, "payload/ollama/models/blobs/sha256-" + sha(blob), blob)
        man = json.dumps({"schemaVersion": 2, "layers": [{"digest": "sha256:" + sha(blob)}]}).encode()
        mfile = put(dest, "payload/ollama/models/manifests/registry.ollama.ai/library/llama3.2/3b", man)
        items.append({"id": "ollama-model-llama3.2-3b", "kind": "ollama-model", "tier": "floor", "target": "ollama/models",
                      "files": [mfile, bfile], "network_fallback": {"ollama_pull": "llama3.2:3b"}})
        items.append({"id": "model-silero-vad", "kind": "model", "tier": "floor", "target": "models/silero-vad",
                      "files": [put(dest, "payload/models/silero-vad/onnx/model.onnx", b"fake onnx")],
                      "network_fallback": None})
        items.append({"id": "avatar-prof_duke", "kind": "avatar", "tier": "floor",
                      "target": "data/upstream/avatars/prof_duke",
                      "files": [put(dest, "payload/avatars/prof_duke/coords.pkl", b"coords v1"),
                                put(dest, "payload/avatars/prof_duke/full_imgs/00000000.png", b"png v1")],
                      "network_fallback": None})
        items.append({"id": "clips-am_michael", "kind": "clips", "tier": "floor", "target": "data/clips/am_michael",
                      "files": [put(dest, "payload/clips/am_michael/abc123/meta.json", b'{"text": "Hello"}\n'),
                                put(dest, "payload/clips/am_michael/abc123/audio16k.wav", b"RIFF fake")],
                      "network_fallback": None})
        items.append({"id": "model-qwen3-tts", "kind": "model", "tier": "upgrade", "target": "models/qwen3-tts",
                      "files": [put(dest, "payload/models/qwen3-tts/README.txt", b"flagged upgrade\n")],
                      "network_fallback": None})

    manifest = {"schema": 1, "app_version": APP_VERSION, "built_utc": "2026-10-13T00:00:00Z",
                "commits": {"root": "0" * 40, "upstream": "1" * 40}, "items": items}
    return write_manifest(dest, manifest)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dest")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--huge-gb", type=float, default=0, help="add a sparse model of this many GB (10**9 bytes)")
    a = ap.parse_args()
    m = build(a.dest, a.full)
    if a.huge_gb:
        m = add_sparse_item(a.dest, int(a.huge_gb * 10**9))
    print("fake stick at %s: %d items, %d files" % (a.dest, len(m["items"]), sum(len(i["files"]) for i in m["items"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
