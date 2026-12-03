# Stick install test in WSL (offline sandbox)

Runs the real stick's `setup.sh` on the laptop the way the box would, without touching the ports the laptop's
own demo uses. Added 2026-10-15 after four runs done by hand. Not shipped on the stick or in the app export.

**What it is**
- A fresh user `sfteam` (no password, no sudo), like the team profile on the box.
- A network namespace `sfnet` with loopback plus a fake LAN (`dummy0`, 10.77.0.1/24) and nothing behind it.
  - There is no internet, so the run proves the stick alone is enough for the floor tier.
  - The services' ports (8443, 8444, 38100, 38110, 11535) stay inside the namespace and never reach Windows.
  - WebRTC still has a non-loopback address, like the box on a network. The separate air-gapped variant below
    uses loopback only; the current client and server both retain loopback candidates.
- The `laptop8g` profile: foreground supervisor, floor tier, no driver step.

**Run it** (from PowerShell, with the stick in as D:; `$d` is this folder as a WSL path)

```
$d = "/mnt/c/SprintForge/deploy/ubuntu/wsltest"
wsl -d Ubuntu-24.04 -u root -- bash "$d/prep-root.sh"
wsl -d Ubuntu-24.04 -u root -- bash "$d/run-install.sh" /mnt/c/SprintForge/sf-stage/wsltest-install.log --yes
```

1. **Prepare.** `prep-root.sh` creates the user and the namespace. WSL forgets the namespace when it restarts, so run
   it before each session.
2. **Install.** `run-install.sh LOG [setup args]` mounts D: at `/mnt/sfstick` and runs setup as `sfteam` inside the
   namespace.
   - The professor token line is masked before it reaches the log.
   - It keeps running in the foreground once SprintForge is up, so start it from a background shell.
   - Leave out `--yes` to answer on the setup page instead. Run `start-bridge.sh LOG` as root in parallel: it waits
     for the page link in the log, then bridges that port (plus kiosk 8444 as 48444) to Windows with `nsbridge.py`.
     The page must connect within 45 s of the plan question.
3. **Exam check.** `run-exam.sh [DEST]` runs `edge_rehearsal.py`, a headless two-question exam through the kiosk
   listener with the installed backend venv. Frames and the log go to DEST (default `sf-stage/wsltest-e2e`).
   The pass bar is about 25 fps, 720x960 and loud audio frames in every spoken turn.
4. **Stop.** `stop-sandbox.sh` sends Ctrl-C to setup's supervisor and waits until the GPU is free.

**Known limits:** no Secure Boot, kernel or driver checks, no sm_120 timing, and no kiosk browser. Those are
judged on the box only. The runs above use the foreground supervisor; the box's own path (systemd user units) is
the next section.

## Box profile under systemd (added 2026-10-15)

`run-box-systemd.sh` runs setup with `--profile box --no-driver --yes --no-ui`, so the units are installed into
`~/.config/systemd/user` and started by sfteam's own user manager, exactly as on the box: doctor, self-test,
`sfctl start`, then `sfctl status/stop/start/collect`, the `OnFailure=` crash bundle and `sfsetup resume`.

## Air-gapped rehearsal (2026-10-22)

`run-airgap.sh` creates a fresh network namespace with only `lo`, no default route and no dummy LAN. It refuses
removable-drive paths and never mounts D:. Use an explicit local, verified image built from the source under
test, and an existing unprivileged test user (default `sfteam`). No packages are installed from the network.

```powershell
$test = '/mnt/c/path/to/SprintForge/deploy/ubuntu/wsltest/run-airgap.sh'
wsl -d Ubuntu-24.04 -u root -- bash $test --fixtures
# After a reviewed release image is available locally:
wsl -d Ubuntu-24.04 -u root -- bash $test /path/to/local/image /path/to/rehearsal.log
```

The fixture mode runs the real `setup.sh` with tiny synthetic payloads, confirms persistent on-box mode and no
certificates, then checks the installed wrapper's doctor/selftest dispatch. Those runtime commands are stubs,
so that mode does not establish actual media, model, driver or GPU readiness. The real-image mode runs the
real installation into a new temporary home, starts its foreground services, runs doctor and the media
self-test, checks that 8443 is absent, and stops only that isolated instance on exit. It retains its evidence
folder. It does not install desktop entries or edit the test user's shell because it uses `--no-systemd`.

For this change, fixture execution can be done without building the next USB update. The real-image rehearsal
requires the later approved image and sufficient disk space for its complete payload. It remains separate from
the unplugged exam rehearsal and GNOME checks on the physical Ubuntu box.

**Isolation.** WSL relays every listener of its root network namespace to Windows (`wslrelay.exe`), so the
user manager itself is moved into `sfnet` with a drop-in that stays in place:

```
/etc/systemd/system/user@1001.service.d/sfnet.conf     (1001 = id -u sfteam)
[Service]
NetworkNamespacePath=/run/netns/sfnet
```

It fails closed: after a WSL restart `/run/netns/sfnet` is gone and `user@1001.service` refuses to start
(status 225/NETWORK), so no unit can ever bind in the root namespace. Root plays the server administrator and grants linger.
WSL only: `/usr/local/bin/nvidia-smi` links to `/usr/lib/wsl/lib/nvidia-smi`, because `ExecStartPre=nvidia-smi -L`
is resolved in systemd's fixed search path (on the box the driver puts it in `/usr/bin`).

**Run it** (PowerShell, as root in WSL; keep one `wsl` window open for the whole run, or WSL shuts the distro
down when idle and the namespace and the user manager go with it)

```
$d = "/mnt/c/SprintForge/deploy/ubuntu/wsltest"
wsl -d Ubuntu-24.04 -u root -- sleep 14400            # keep-alive, in its own window
wsl -d Ubuntu-24.04 -u root -- bash "$d/run-box-systemd.sh" prep
$img = "SF_TEST_SRC=C:/SprintForge/deploy/ubuntu/build/stick"   # forward slashes (wsl
                                                                       # eats backslashes); leave it out for D:
wsl -d Ubuntu-24.04 -u root -- env $img bash "$d/run-box-systemd.sh" install /mnt/c/SprintForge/sf-stage/wsltest-box.log
wsl -d Ubuntu-24.04 -u root -- bash "$d/run-box-systemd.sh" iso
wsl -d Ubuntu-24.04 -u root -- bash "$d/run-box-systemd.sh" sfctl status
wsl -d Ubuntu-24.04 -u root -- bash "$d/run-box-systemd.sh" crash backend
wsl -d Ubuntu-24.04 -u root -- bash "$d/run-box-systemd.sh" stop
```

- `prep` also proves the manager is inside `sfnet` (`ip netns identify` of its pid) and stops if it is not.
- `iso` lists our ports in the root namespace (expect none) and inside `sfnet`. From Windows,
  `Get-NetTCPConnection -State Listen -LocalPort 8443,8444,38100,38110,11535` must show nothing new.
- `sfctl ARGS` runs `~/sprintforge/bin/sfctl` as sfteam in the namespace with `XDG_RUNTIME_DIR` and
  `DBUS_SESSION_BUS_ADDRESS` of its manager, under `setsid` (no terminal, so the professor URL is never printed;
  `sfctl start` names the token file instead).
- `stop` runs `sfctl stop`, shows the GPU memory, stops the user manager and turns linger off. The drop-in stays.
