"""Exercise the real setup.sh in a loopback-only namespace with tiny, declared synthetic payloads."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "deploy/ubuntu/tests"))
import make_fake_stick


def main():
    with tempfile.TemporaryDirectory(prefix="sf-airgap-fixture-") as tmp:
        base = Path(tmp)
        image, home, run = base / "image", base / "home", base / "run"
        make_fake_stick.build(str(image), full=True)
        home.mkdir(); run.mkdir()
        import pwd
        user = pwd.getpwnam("nobody")
        for root, dirs, files in os.walk(base):
            os.chown(root, user.pw_uid, user.pw_gid)
            for name in files:
                os.chown(Path(root) / name, user.pw_uid, user.pw_gid)
        env = dict(os.environ, HOME=str(home), XDG_RUNTIME_DIR=str(run), SF_HOME=str(home / "station"))
        command = ["runuser", "-u", "nobody", "--", "env", "HOME=" + str(home), "XDG_RUNTIME_DIR=" + str(run),
                   "bash", str(image / "setup.sh"), "--sf-home", str(home / "station"), "--airgap", "--no-network",
                   "--no-systemd", "--profile", "laptop8g", "--no-driver", "--no-sudo", "--no-ui", "--yes", "--until", "install"]
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=180)
        if result.returncode:
            print(result.stdout[-6000:], result.stderr[-2000:])
            return result.returncode
        values = (home / "station/env").read_text()
        assert "SF_AIRGAP=1" in values and "SF_AIRGAP_ACTIVE=1" in values
        assert "SF_LAN_IP=127.0.0.1" in values
        assert not (home / "station/tls/ca.key").exists()
        for command in ("doctor", "selftest"):
            checked = subprocess.run(["runuser", "-u", "nobody", "--", str(home / "station/bin/sfctl"), command],
                                     env=env, capture_output=True, text=True, timeout=10)
            assert checked.returncode == 0, checked.stderr
        print("PASS: real setup.sh installed a synthetic payload without a route, LAN address or certificates")
        print("PASS: installed wrapper dispatched doctor and selftest to fixture commands")
        print("LIMIT: fixture model/runtime commands are stubs; this is not a GPU or media self-test")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
