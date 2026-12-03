# Room 2011 class server: the grader flow

How a grader (or a teammate rehearsing for one) reaches SprintForge on the server administrator's shared class
server and runs it. Written 2026-11-09 from the Sprint 3 server integration; sign-in steps updated 2026-11-24
from `deploy/project/start.sh` (lines 4-9 and 92).

What has run on the server, per [STATUS.md](../../../../team/STATUS.md) (overnight log of 10 to 11
November; the log is not in this repository) and
[history.jsonl](../../../../../benchmarks/server/history.jsonl) (one row per Courier field test):

- 2026.11.10-3: seen on the server by Pat in the room, 2026-11-10.
- 2026.11.10-4, 2026.11.10-5, 2026.11.10-6 and 2026.11.11-1 to 2026.11.11-4: server self-test only
  (18 of 18 checks each, about 25 fps, 2026-11-10 and 2026-11-11); nobody saw or heard them. The
  laptop tests for 2026.11.10-5 and -6 are in STATUS.md.
- 2026.11.11-4 is the newest release with a self-test (job 86e26e54). The Sprint 3 integration record (
  2026-11-12) calls it "running on the Room 2011 server since Nov 11". Whether it is still the active
  release: TO CONFIRM with `sprintforge rollback --list`.

The [deployment guide](../../../../handbook/deployment.md) section 1 has the same table with each job.

STATUS.md does not say which release first ran the professor-account sign-in (added 2026-11-10,
faculty ticket update) or the prof-ticket line that `start.sh` prints now. Treat the sign-in steps below as
from source until a dated server run is recorded in `../output/sprint-<n>-deploy.md`.
The [deployment guide](../../../../handbook/deployment.md) covers installing a release.

Ports are not restated here. Their single home is
[CONTRACT.md](../../../../../deploy/ubuntu/CONTRACT.md) section 3, plus its "Class server update"
at the top.

## 1. Check the laptop is on the lab network

1. Join one of the two lab Wi-Fi networks with the VPN off. The Wi-Fi password is
   given out in class; it is never written in this repository.
2. Check that the laptop got a lab-network address:
   - Windows: `ipconfig`, then read "IPv4 Address" under the Wi-Fi adapter.
   - macOS: `ipconfig getifaddr en0`.
   - Linux: `ip -4 addr show`.
3. Any other address (home network, phone hotspot, VPN still on) means the server is not reachable.
   Fix the network first; nothing below will work.

## 2. Log in to the team account

```sh
ssh sprintforge@192.0.2.254
```

`sprintforge` is the team login used in [the grader README](../../../../../deploy/project/README.md);
use the account name the server administrator issued if it differs. The account has no sudo. Anything that needs an
admin goes to the server administrator and can take days.

## 3. Install the three grader files (once per release)

`~/project` must hold `start.sh`, `stop.sh` and `README.md`. They live in
[deploy/project/](../../../../../deploy/project/). On the server, after a release is installed:

```sh
sh ~/sprintforge/app/current/deploy/project/install.sh
```

[install.sh](../../../../../deploy/project/install.sh) copies the three files into `~/project`, sets
the execute bit and keeps any different older copy as `NAME.bak-<timestamp>`. It needs no sudo.
Copying with `scp` from Windows also works, but then run `chmod 755 ~/project/start.sh
~/project/stop.sh` on the server, because the execute bit is lost.

## 4. Start

```sh
cd ~/project
./start.sh
```

If the execute bit is missing, `sh start.sh` does the same.
[start.sh](../../../../../deploy/project/start.sh) runs `sprintforge start`, waits for the station
and logs everything to `~/project/logs/run.txt` (the run before is kept as `logs/run.prev.txt`).

**The address comes from the `start.sh` output.** On success it ends with "SprintForge is running."
and a "Student view" line carrying the address `sprintforge start` itself printed. Do not type an
address from memory or from an older note. No professor URL or password is printed. A professor
opens the address followed by `/?mode=live`, picks Professor and signs in with a professor account
(`docs/professor-accounts.md`). The team signs in as the operator with a one-time ticket: run
`~/.local/bin/sprintforge prof-ticket` in this SSH login, then within 60 seconds open the address
followed by `/prof/ticket` on the laptop and paste the line it printed.

`start.sh` fails loudly instead of handing out a dead address:

| Output | Meaning | Next step |
|---|---|---|
| `FAILED: sprintforge start exited N` | the station did not come up | `~/.local/bin/sprintforge status`, then `sprintforge logs edge` (or `gateway`, `backend`) |
| `FAILED: SprintForge started for this box only` (exit 3) | it runs, but laptops cannot reach it: LAN TLS did not verify, or there is no LAN address | `~/.local/bin/sprintforge fix`, then `./start.sh` again |
| `SprintForge is not installed for this account` (exit 2) | no `sprintforge` command for this login | install a release ([deployment guide](../../../../handbook/deployment.md)) |
| the ticket page says the ticket was used or expired | more than 60 s passed, or it was pasted twice | run `sprintforge prof-ticket` again and paste the new line |

Running `./start.sh` again while the station is up is safe; it prints the addresses again.

## 5. Run an exam from a laptop

Follow "Run an exam" in [the grader README](../../../../../deploy/project/README.md). In short: open
the student address in Chrome, Edge or Firefox on a laptop (never the server's own browser), accept
the one self-signed certificate warning, accept consent, allow the microphone, answer out loud. The
professor signs in at the address followed by `/?mode=live` with a professor account, or the team
uses a prof-ticket (section 4), to see the session. A start after `./stop.sh` signs every professor
browser out, so sign in again.

Quick health check from the laptop: the student address host and port followed by `/gw/health`
should answer. It is one of the few gateway paths the edge lets students reach.

## 6. Stay logged in, then stop

- **Keep the SSH login open while exams run.** The services are this account's own
  `systemctl --user` units. Without linger they stop when the account's last login ends.
- When finished:

  ```sh
  cd ~/project
  ./stop.sh
  ```

  [stop.sh](../../../../../deploy/project/stop.sh) stops every SprintForge service and frees our
  share of the shared GPU. It is safe to run when nothing is running.

## 7. Rehearse before every checkpoint

The server administrator's guide asks each team to test the exact grader sequence from a clean start: log in,
`cd ~/project`, read `README.md`, `./start.sh`, run an exam from a laptop, `./stop.sh`. Anything the
grader has to type that the README did not tell them counts against the deployment grade.

## 8. Rollback

`sprintforge rollback` refuses a release from before the team port range while `$SF_HOME/env` names
the new ports; `--legacy-ports` overrides it and moves the station into Team7's range until the next
roll forward. Details: CONTRACT.md "Class server update", "Rollback caveat". Treat it as a short
emergency step on the class server.

## 9. Open questions for the server administrator

Pat asks these; no agent sends them. Record each answer here with its date.

1. **Image vs native.** The guide says the solution lives in `~/project` and "what you hand in is an
   image". SprintForge runs natively: the runtime is in `~/sprintforge` behind the three `~/project`
   wrappers, with `systemctl --user` units and no `compose.yaml` or container image. Is that
   acceptable, or must everything sit under `~/project`, or be an image?
2. **UDP.** WebRTC media uses a UDP range we placed inside our team range (CONTRACT.md section 3).
   The guide only speaks of TCP web ports. Is UDP allowed, is it inside the range enough, and is the
   server firewall on? The loopback-only internal ports also sit outside the range; must they move?
3. **Linger.** Without `loginctl enable-linger` for the team account, SprintForge stops when the
   last login ends, so a grader must keep the SSH session open. Will he enable linger, or is
   "stay logged in" the expected practice?

Answers: `<none yet>`.
