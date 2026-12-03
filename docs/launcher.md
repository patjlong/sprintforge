# Opening SprintForge from Pat's Windows laptop

The room IP shown here is a documentation example. Use the address supplied by your lab administrator.

Trello card: "Ubuntu application launcher" (Pat and Joseph). Written 2026-11-09.

Since 2026-11-10 a professor can also sign in with a **username and password** on the chooser's Professor page, with
no launcher at all: see [professor-accounts.md](professor-accounts.md). The ticket sign-ins below are now the team's
**operator** sign-ins, which see every professor's records.

From the laptop, SprintForge opens as Student or Professor in one click. You can use a desktop shortcut, the chooser
page at the bare address, or a browser bookmark. There are two targets:

| Target | Address | Professor sign-in |
|---|---|---|
| **Room 2011 server** | `https://192.0.2.254:8600` (box profile, started by `~/project/start.sh` over SSH) | A professor account (username and password), or a one-time ticket for the team, see below |
| **This laptop** | `http://127.0.0.1:38111` (`Start-SprintForge.ps1`) | **None.** The laptop copy is a single-user development copy |

## Set it up once

You need the Rust toolchain (`cargo`) and the Windows OpenSSH client (`ssh`, built into Windows 11). You also need an
SSH key for `sprintforge@192.0.2.254`. With a password instead of a key, ssh asks for it in the launcher's window.

```powershell
cd tools\sfopen
cargo build --release
.\target\release\sfopen.exe shortcuts
.\target\release\sfopen.exe room trust
```

`sfopen room trust` (the **SprintForge Trust (Room 2011)** shortcut) makes this laptop trust the server's HTTPS
certificate, so the browser shows no warning for it. It fetches `~/sprintforge/tls/ca.crt` over the SSH login, checks
that it is a CA with critical name constraints (it can vouch only for the lab subnet, the server's name and
127.0.0.1, never for other sites), and adds it to **your own** Trusted Root store with
`certutil -user -addstore Root`. Windows asks you to confirm and shows the thumbprint; sfopen prints the same one
first. It is for this Windows user only, not the whole machine. To remove it, run the line sfopen prints at the end:
`certutil -user -delstore Root <thumbprint>`. The server makes a new CA every 30 days and after a room move, so run
it again when the Professor shortcut says the certificate is not trusted. Edge and Chrome use the Windows store.
Firefox does when `security.enterprise_roots.enabled` is true in `about:config`.

`sfopen shortcuts` puts eight shortcuts on the Desktop. `--dir FOLDER` writes them somewhere else, and `--dry-run`
only lists them:

| Shortcut | What it does |
|---|---|
| SprintForge (Room 2011) | Opens the chooser on the server (`https://192.0.2.254:8600/?mode=live`) |
| SprintForge Student (Room 2011) | Opens Student on the server |
| SprintForge Professor (Room 2011) | Checks the server's certificate, signs this browser in with a one-time ticket, then opens Professor |
| SprintForge Trust (Room 2011) | Once, and after the server renews its CA: trusts the server's certificate for this Windows user |
| SprintForge Start (Room 2011) | Runs `~/project/start.sh` over SSH and keeps that login open |
| SprintForge (Laptop) | Starts the laptop copy if it is not running, then opens the chooser |
| SprintForge Student (Laptop) | The same, then opens Student |
| SprintForge Professor (Laptop) | The same, then opens Professor (no sign-in on the laptop) |

The `.lnk` shortcuts run `sfopen.exe` from where it was built, so leave it in place. Each one opens a console
window. When something fails, and always when **Start** or **Trust** ends, the window stays open with "Press Enter
to close this window", so the message can be read. If you move it outside the
repository, set `SF_REPO` to the SprintForge folder so the laptop shortcuts can find `Start-SprintForge.ps1`.

## Bookmarks

`sfopen urls` prints the addresses that are safe to bookmark. None of them holds a credential:

- Room 2011 chooser: `https://192.0.2.254:8600/?mode=live`
- Room 2011 Student: `https://192.0.2.254:8600/?mode=live#/student`
- Laptop chooser: `http://127.0.0.1:38111/?mode=live`

Bookmark the **chooser**, not a Professor page. A professor sign-in lasts until SprintForge next starts after a
stop: every such start writes a new professor token, and the sign-in cookie is derived from it. Running Start again
while SprintForge is already up keeps sign-ins. `sprintforge prof-revoke` on the server signs every professor
browser out at once. After that, a Professor page says "Sign in as Professor" and explains why, so a stale bookmark
is not a dead end. There is no professor link to bookmark: `start.sh` prints none, and the server refuses
`/prof?token=...` over the network.

## Before a demo

Added 2026-11-11. From the laptop that will present, on the lab Wi-Fi, after **SprintForge Start (Room 2011)**:

```text
sfopen room check
```

It answers three questions before anyone is watching: does the server answer, does this laptop trust its
certificate, and have the examiner voice and speech recognition finished starting? It uses no SSH and handles no
secret: it opens the HTTPS port the way the browser would and reads the server's public health page (the one the
student page polls). Every line starts with PASS or FAIL:

```text
PASS the server answered on 192.0.2.254:8600
PASS this laptop trusts the server certificate
PASS the server answered the health check
PASS the examiner voice is ready
PASS speech recognition is ready
This check does not verify the certificate pin. Professor sign-in still does.
SFOPEN CHECK PASS
```

| A line that says | Means | Do this |
|---|---|---|
| `FAIL the server did not answer on ...` | Nothing listens there, or the laptop is not on the lab network | Check the Wi-Fi, then run **SprintForge Start (Room 2011)** |
| `FAIL this laptop does not trust the server certificate yet: run sfopen room trust` | The room CA is not imported for this Windows user (or it was renewed) | Run **SprintForge Trust (Room 2011)**, then check again |
| `FAIL the health check did not answer` or `answered HTTP ...` | The front door is up but the exam engine behind it is not | Wait a minute and check again; if it stays, look at `sprintforge status` on the server |
| `FAIL the examiner voice is still starting` / `FAIL speech recognition is still starting` | The models are still loading after a start | Wait and check again: a first start can take a few minutes |
| `... is not reported` | The health page did not say | The server runs a release this check does not know; check in the browser instead |

The last line is `SFOPEN CHECK PASS` (exit code 0) or `SFOPEN CHECK FAIL (1 problem)`, `(2 problems)` and so on (exit code 1).
`sfopen --dry-run room check` prints the steps and runs nothing.

What it does not check: the certificate pin (the Professor shortcut does, before every sign-in), the examiner's
picture and sound, a microphone, or a professor sign-in. It measures; it cannot see or hear. **Not run against the
real server yet** when this was written: the tests use a stand-in for PowerShell, and the PowerShell request
itself was run only against this laptop.

## A typical Room 2011 session

0. Once per CA (see above): **SprintForge Trust (Room 2011)**.
1. Double-click **SprintForge Start (Room 2011)**. The team account's services stop when its last login ends, and
   this window is that login. So until the exams are over:
   - keep the window open;
   - keep the laptop **plugged in and awake**. Do not close the lid or choose Sleep, and set Windows not to sleep
     on power for the session. The window asks Windows not to sleep on its own, but it cannot stop a closed lid;
   - stay on the lab Wi-Fi. ssh gives up after about 90 seconds without the network (3 missed keepalives, 30 s apart).

   If the login ends for any of these reasons, **SprintForge stops on the server for every student, mid-exam too**.
   sfopen does not reconnect. The window then says why and stays open; run Start again, and professors sign in
   again. Surviving a laptop disconnect would need the server to keep the services without a login (systemd
   lingering, which needs the administrator, or another holder on the server). Neither is available, so this is a
   limit of the Room 2011 setup.
2. Double-click **SprintForge Professor (Room 2011)**. The browser opens Professor View, already signed in, with no
   certificate warning.
3. Give students `https://192.0.2.254:8600/?mode=live#/student`, or open **SprintForge Student (Room 2011)**.
   Student laptops without the CA see one certificate warning. The Student page carries no professor credential,
   so that warning cannot expose the professor sign-in, but importing the CA on lab laptops is still better.

If a certificate warning ever appears on the Professor page, close the tab and do not continue: the certificate
checked out a moment before, so something on the network is not the server.

## How the professor sign-in stays safe

The rule for this card: the professor credential is never stored in a bookmark, a shortcut, a URL history entry, a
command line other users can see, or a log.

- **One-time tickets.** `sprintforge prof-ticket` on the server (`controller/prof_ticket.py`) prints a fresh ticket
  of 32 random bytes. It works once, for 60 seconds, and only for the current launch. The server stores only a
  SHA-256 of it, in `$XDG_RUNTIME_DIR/sprintforge/prof-tickets` (mode 0700). At most 8 tickets wait at once. Only
  the team account that runs the station can mint one, because only it can read the token file and write that
  folder.
- **A new token per launch.** `sprintforge start` writes a new professor token, and removes every waiting ticket,
  whenever SprintForge was not running. The professor cookie is an HMAC of the token, so every cookie and ticket
  from an earlier launch stops working. `sprintforge prof-revoke` does the same at any time.
- **The server's identity is checked first.** The ticket command also prints the SHA-256 of the HTTPS certificate
  the server serves (`prof-ticket --pin`), over the same authenticated SSH login. Before writing any page, sfopen
  connects to `https://192.0.2.254:8600` the way the browser will (Windows' TLS, through PowerShell) and
  refuses unless that port presents exactly that certificate and Windows trusts it (`room trust`). A mismatch is
  reported as a possible interception, and the ticket is dropped unused.
- **Fetched into memory.** The Professor shortcut runs `ssh -T sprintforge@192.0.2.254 '<prof-ticket command>'`.
  The ticket comes back on ssh's output, which `sfopen` reads into memory and never prints. Nothing secret is on the
  ssh command line.
- **Posted in a form body.** `sfopen` writes a small page under `%LOCALAPPDATA%\SprintForge\launcher\handoff`, a
  folder only Pat's account can read. The browser opens the page by file path. The page POSTs the ticket to
  `https://192.0.2.254:8600/prof/ticket`, so the ticket never appears in an address, browser history, the
  browser's command line, or the server's access log (the edge logs method, route and status only). The edge burns
  the ticket, sets the same HttpOnly, Secure, SameSite=Strict professor cookie as before, and redirects to
  Professor View. `sfopen` deletes the page after 15 seconds. A later run sweeps any page older than a minute.
- **Start never echoes the server.** `SprintForge Start` runs `start.sh` with all of its output kept on the server
  (`>/dev/null`), and `sfopen` reads back only two fixed marker lines. Since 2026-11-09 `sprintforge start` prints
  no professor link or token at all, so that output holds nothing secret either way.
- **Never the token file.** `sfopen` never reads `prof-token` over SSH and never opens `/prof?token=`.
  `tools/sfopen/tests/no_leak.rs` runs the real binary against a fake ssh that prints the professor link on purpose.
  It checks that sfopen's stdout and stderr hold no `token=`, no token and no ticket, and that ssh never received
  either on its command line.

The edge route `POST /prof/ticket` is the only POST that does not need the `X-SprintForge` header, because a
plain HTML form cannot send one. Without a valid ticket it changes nothing. A replayed, expired, forged or
earlier-launch ticket gets 403 and no cookie. `GET /__sf/prof/status` tells the page whether the professor
cookie is present and current (`missing`, `stale` or `unavailable`), and since 2026-11-10 who it belongs to:
`"account"` (`username`, `display_name`, `is_test`, or null) and `"operator"` (true for a ticket or kiosk sign-in).
It never returns a secret. `POST /prof/login` (username and password, JSON, with the `X-SprintForge` header) and
`POST /prof/logout` are described in [professor-accounts.md](professor-accounts.md).

`GET /prof?token=...` works only on the server's own kiosk listener (`http://127.0.0.1:8699`), for the server
desktop's **SprintForge Professor** shortcut and the app window. Over the network it always answers 403, so the
token can never reach a laptop's address bar or history. Nothing prints the token any more.

Without sfopen (a grader on another laptop): run `~/.local/bin/sprintforge prof-ticket` in an SSH login to the
server, open `https://192.0.2.254:8600/prof/ticket`, paste the line within 60 seconds and press **Sign in**.
The form POSTs the ticket, so it never appears in an address. That path has no certificate pin, so use it only
on a laptop that trusts the room CA (no warning) or for testing.

## The laptop copy has no professor gate

On the laptop profile the gateway checks nothing, and the Vite page on `127.0.0.1:38111` reaches every professor
route. Both listen on 127.0.0.1 only, so nothing is exposed on the network. Anyone at this laptop can open
Professor, though. The chooser says so on the laptop. Use it as a single-user development copy, and never let a
student use the laptop's session; give students the Room 2011 address. The chooser has no "professor password",
because a check in the page would be easy to bypass and would put a credential in the page. A real split on the
laptop would need the edge, with its cookie gate, in front of the laptop services.

`Start-SprintForge.ps1 -Open chooser|student|professor` opens the chosen page. When this folder's SprintForge
already runs, the script opens that page and exits 0 instead of failing on busy ports, so double-clicking a
shortcut twice is fine.

## Commands

```text
sfopen [--dry-run] [--no-browser] <command>
  local [chooser|student|professor]   the laptop copy (starts it when needed)
  room  [chooser|student|professor]   the Room 2011 server
  room start [--open ROLE]            start.sh over ssh, then hold the login open
  room trust                          trust the server's certificate for this Windows user
  room check                          before a demo: PASS or FAIL lines for the server, the certificate, voice and speech
  shortcuts [--dir DIR]               write the desktop shortcuts
  urls                                print the bookmarkable addresses
```

`--dry-run` prints the plan and runs nothing: no SSH, no PowerShell, no browser. `--no-browser` does the work but
prints the page it would open.

| Setting (environment) | Default |
|---|---|
| `SF_ROOM_HOST` | `192.0.2.254` (example; set this to your lab server) |
| `SF_ROOM_PORT` | `8600` (the box profile's edge port; a test keeps it equal to `controller/station_ports.py`) |
| `SF_ROOM_SSH` | `sprintforge@<SF_ROOM_HOST>` (an ssh config alias works too) |
| `SF_LOCAL_PORT` | `38111` (a test keeps it equal to `Start-SprintForge.ps1`) |
| `SF_REPO` | the folder above `sfopen.exe` that holds `Start-SprintForge.ps1` |
| `SF_LAUNCHER_STATE` | `%LOCALAPPDATA%\SprintForge\launcher` |
| `SF_SSH_EXE` | `ssh` |
| `SF_TLS_PROBE_EXE` | unset: the PowerShell certificate check and health request. Tests only: a fake that prints their results |

## Checks

```powershell
cd tools\sfopen
cargo fmt --check
cargo clippy --all-targets -- -D warnings
cargo test
cd ..\..
py -3.12 -m unittest discover -s controller/tests -p "test_prof_ticket.py"
py -3.12 -m unittest discover -s controller/tests -p "test_edge.py"
py -3.12 -m unittest discover -s controller/tests -p "test_station_robustness.py"
py -3.12 -m unittest discover -s deploy/ubuntu/tests -p "test_project_scripts.py"
node --test upstream/web/src/sprintforge/roleChoice.test.js
```

Not verified yet: the real Room 2011 server, real SSH to it, `room trust` importing the real CA on Pat's laptop
(the tests only dry-run it; the CA checks ran against a locally made CA without importing it), a browser on Pat's
laptop with the server's certificate, and the server running a release that has `sprintforge prof-ticket --pin`. Older releases answer "Unknown
command", and the Professor shortcut then says the server gave no ticket.

The earlier Rust crate in `work/rust-launcher` (an Ubuntu menu launcher, paused 2026-11-09) is separate and is not
used here. It targets the box desktop, opens Student only and still defaults to the old kiosk port 8444.
