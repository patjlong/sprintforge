# deploy/ routing

Everything that builds, installs, starts or ships SprintForge on the Ubuntu box and the Room 2011
class server. Load only the row your task names.

This file sits at `deploy/`, not `deploy/ubuntu/`, on purpose: `deploy/ubuntu/*.md` and
`deploy/project/**` are on the export allowlist (`deploy/ubuntu/export_allowlist.txt`) and ship to
the box. `deploy/CONTEXT.md` matches neither, so it stays in the repository.

## Deploy a release (start here)

The step-by-step deploy path for the next team (SSH from the lab Wi-Fi, verify, roll back) is the
handbook [deployment.md](../docs/handbook/deployment.md); running the server day to day is
[admin-guide.md](../docs/handbook/admin-guide.md). This file maps the code those pages call.
The USB stick (`build_usb.py` stick image, `sfsetup`, `team_update.py`) is the fresh install and
offline recovery path, not how a release normally reaches the class server.

## Room 2011 class server

- The grader flow, from lab Wi-Fi to `./stop.sh`, and the open questions for the server administrator:
  [room-2011-server.md](../docs/process/stages/04-deploy/references/room-2011-server.md).
- The three files graders use in `~/project`: [project/README.md](project/README.md),
  [project/start.sh](project/start.sh), [project/stop.sh](project/stop.sh).
  [project/install.sh](project/install.sh) copies them into `~/project` without sudo.
- Ports: [CONTRACT.md](ubuntu/CONTRACT.md) section 3 and its "Class server update" at the top. Read
  only those two parts: the file is current despite its "Sprint 2" title, and it is large. Ports are
  not restated in any CONTEXT.md routing file. [project/README.md](project/README.md)
  does restate the port and address; if `SF_LAN_IP` or
  `SF_EDGE_PORT` changes they go stale, so the authoritative student address is the "Student view" line
  that `start.sh` prints.
- Rollback to a release from before the team port range: the "Rollback caveat" bullet in
  CONTRACT.md "Class server update".
- Deploy stage (what to record after a deploy):
  [04-deploy](../docs/process/stages/04-deploy/CONTEXT.md).

## Map

| Path | What it is |
|---|---|
| [project/](project/) | `~/project` wrappers graders run; they call `sprintforge start` and `stop` |
| [ubuntu/CONTRACT.md](ubuntu/CONTRACT.md) | the box contract: layout, ports, units, commands (ships; current despite its "Sprint 2" title; read by section) |
| `ubuntu/build_usb.py` | laptop side: release export (every deploy), stick image and dist packing (fresh install and recovery) |
| `ubuntu/build_dist.py` | laptop side: builds the web `dist/` for the box (CONTRACT.md 10d) |
| `ubuntu/sfsetup/` | setup on the box: plan, ports, install, units, desktop launchers, setup window |
| `ubuntu/stick/` | stick launchers and `START-HERE.txt`; the ELF launchers are binaries, do not load |
| `ubuntu/systemd/` | the `systemctl --user` units and `sprintforge.target` |
| `ubuntu/docker/` | images for the laptop8g pre-box test only, not a server runtime |
| `ubuntu/tests/` | deploy tests, including the ports and `~/project` script tests |
| `ubuntu/team_update.py` | verified code-only USB updates (fresh install and recovery path) |
| `ubuntu/field_intake.py` | laptop side: turns a returned stick into reviewed feedback (CONTRACT.md 10f) |
| `ubuntu/export_allowlist.txt`, `ubuntu/scrub.py` | what ships, and the private-marker scrub run on it |
| `ubuntu/wsltest/` | WSL rehearsal scripts |

## CONTRACT.md by topic

| Topic | Section |
|---|---|
| Class server rules, team range, rollback caveat, `~/project` | "Class server update" (top) |
| Layout under `SF_HOME` | 2 |
| Ports | 3 |
| Environment variables | 4 |
| Edge (`controller/edge.py`) | 9 |
| `sprintforge` commands and units | 10 |
| Stick manifest | 10c |
| Dist build | 10d |
| Box facts | 10e |
| Field kit: diagnostics and feedback | 10f |
| "Launch this" on the box | 10g |
| Setup window | 10h |
| Air-gapped mode and station startup | under 10h |
| Things nobody does, deferred items | 11 |

Code the deploy path calls: `controller/sfctl.py` (the `sprintforge` command) and
`controller/station_ports.py` (ports by profile). See [controller/CONTEXT.md](../controller/CONTEXT.md).
