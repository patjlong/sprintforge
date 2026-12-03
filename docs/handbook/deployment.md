# Deployment guide

Owner: TO ASSIGN

Written 2026-11-24 for the Handover Package. How a SprintForge release gets from a laptop to the Room 2011 class
server, and what to do if the server must be built again from nothing. Running and repairing an installed station
is in [admin-guide.md](admin-guide.md).

Labels used on this page:

- **From source (file)**: read in this repository on 2026-11-24.
- **Seen on server (date, source)**: a person, or the server's own self-test, saw it; the record is named.
- **Not yet automated in git**: a step reconstructed from source because the tool that really did it is not in
  this repository. Rehearse it once before relying on it.
- **TO CONFIRM**: only a named person can supply it.

## 1. The official path is plain SSH

For the next team the official path is **plain SSH from a laptop on the lab Wi-Fi**, using only commands that
exist in this repository. That procedure (section 5) is **PROVISIONAL: not rehearsed on the server**; section 5
also names the paths that have installed releases. Two other things exist and are **not** handed over:

- **The release kit** (`first-run.py`, `field-test.py`, `field-probe.py`, `check_kit_pins.py`, `SHA256SUMS`) is
  built by hand next to the app archive and is **not in git** (from source: `AGENTS.md` "Current state
  2026-11-11", the 2026.11.10-6 bullet on first-run.py; `tools/kitlint/README.md` "Why"). Every recorded server install went through it. Moving it into
  `deploy/ubuntu/` is the largest handover item on the [roadmap](roadmap.md).
- **The Courier** is a Raspberry Pi that Pat owns, with its own code, keys and network setup. It is Pat's
  personal tooling, it is not in this repository, and it is **not handed over**. Its internals are described only
  in Pat's personal notes; nothing here copies its hosts, keys or tokens. Before handover, the Courier's SSH key
  must be **removed from the team account**, or the server administrator's written approval to keep it must be recorded in
  [admin-guide.md](admin-guide.md) section 9 (deploy analysis risk finding: the Pi moves between campus Wi-Fi and
  the isolated lab network, and no approval is on record). Owner of that step: TO ASSIGN.

What has reached the server so far. Sources: `docs/team/STATUS.md` and `AGENTS.md`, which cite Pat's overnight log of
10 to 11 November (not in the repository), and `benchmarks/server/history.jsonl`, one row per Courier field test.
A **server self-test** runs a short sample exam with typed answers and measures the services, the database round
trip and the avatar video stream. Nobody watched or listened, so it is not the same as a person hearing a spoken
exam. The last release a person saw on the server is 2026.11.10-3.

| Release | Evidence | Label |
|---|---|---|
| 2026.11.08-1, 2026.11.09-1, 2026.11.09-2 | Five Courier jobs on 8 and 9 November: 17 of 17 or 18 of 18 checks, about 30 fps, first video frame after about 0.1 s. These ran before MuseTalk (10 November), so their numbers are not comparable with the rows below | Server self-test only (history.jsonl) |
| (none) | Courier job e69c5a25 on 10 November ended `network_failed`: nothing was installed | Courier trip only (history.jsonl) |
| 2026.11.10-3 | Confirmed by Pat in the room on 10 November. Courier job d211c397 the same evening: 18 of 18 checks, 24.99 fps | Seen on server (2026-11-10, STATUS.md); also a server self-test (history.jsonl) |
| 2026.11.10-4 | Courier job 60c35db8: installed, 18 of 18 checks, 25.0 fps, first video frame after 0.52 s | Server self-test only (2026-11-10, STATUS.md and history.jsonl) |
| 2026.11.10-5 | Courier job b074eee9: 18 of 18 checks, 24.99 fps. Job 553eb3bc ten minutes earlier failed (`action_failed`, 3 of 18) | Server self-test only (2026-11-11, history.jsonl). The laptop tests are in STATUS.md |
| 2026.11.10-6 | Courier job 861d8045: 18 of 18 checks, 25.0 fps | Server self-test only (2026-11-11, history.jsonl). The laptop tests are in STATUS.md |
| 2026.11.11-1, -2, -3 | Courier jobs 18282ae3, bc305288 and e7fa4e3a: 18 of 18 checks each, 24.98 to 25.0 fps | Server self-test only (2026-11-11, history.jsonl) |
| 2026.11.11-4 | Courier job 86e26e54: 18 of 18 checks, 24.99 fps, first video frame after 0.50 s. The Sprint 3 integration record (2026-11-12) calls it "running on the Room 2011 server since Nov 11" | Server self-test only (2026-11-11, history.jsonl). Whether it is still the active release: TO CONFIRM with `sprintforge rollback --list` |

## 2. Class server rules

From source (`deploy/ubuntu/CONTRACT.md` "Class server update", `docs/process/stages/04-deploy/references/room-2011-server.md`
and the grader page `deploy/project/README.md`), the server administrator's Server Guide V2 as the team read it on 2026-11-09:

- The server is in Room 2011 and is reached by SSH from a laptop on one of the two lab Wi-Fi
  networks (VPN off, an address on the lab network). The Wi-Fi password is given out in class and is never
  written in this repository.
- **Our port range is 8600 to 8699.** HTTPS on 8600 (the only LAN listener), the on-box kiosk on 127.0.0.1:8699,
  WebRTC media on UDP 8601 to 8698. The UDP choice waits on the server administrator's confirmation
  ([known-issues.md](known-issues.md) KI-17). The loopback ports 38100, 38110, 38130 and 11535 sit outside the
  range.
- **Graders run `./start.sh` and `./stop.sh` in `~/project` and read its README.md.** The runtime itself lives in
  `~/sprintforge`.
- **The server has no internet.** Nothing installs from the network there.
- **The account has no sudo.** Anything that needs an administrator goes to the server administrator and can take days.
- **Stay logged in during an exam**: the services are user units and stop with the last login unless linger is
  enabled (open question).
- **Rehearse the grader's exact sequence** from a clean start before every checkpoint: log in, `cd ~/project`,
  read README.md, `./start.sh`, run an exam from a laptop browser, `./stop.sh`.
- From a Windows laptop the optional `sfopen` shortcuts open Student or Professor in one click
  (`docs/launcher.md`). They are a laptop convenience, not part of the server release.

## 3. Prerequisites on the laptop

From source (`deploy/ubuntu/build_usb.py`, `deploy/ubuntu/build_dist.py`, [getting-started.md](getting-started.md)
section 4):

- Python 3.12 (`py -3.12` on Windows) and Node.js with npm, for the web build.
- A clone of this repository on the branch being released, with a clean working tree.
- The lab Wi-Fi and the team SSH account (the account name and its password come from the server administrator; who holds them
  after the semester is TO CONFIRM).
- For a **code-only** release nothing else is needed. The models, wheels and Ollama runtime are already on the
  server and are not rebuilt by this path.

## 4. Build the release (laptop)

Checked against `--help` on 2026-11-24. Pick a new version string; never reuse one that is already unpacked on the
server. `V` below stands for it, for example 2026.12.01-1.

```text
py -3.12 deploy/ubuntu/build_usb.py export --version V --dry-run
py -3.12 deploy/ubuntu/build_usb.py export --version V
py -3.12 deploy/ubuntu/build_usb.py dist --version V
py -3.12 deploy/ubuntu/build_usb.py scrub --version V
```

- `export` copies only the allowlisted files (`deploy/ubuntu/export_allowlist.txt`) into the build folder,
  scrubs them for private markers, and writes a deterministic tar, `deploy/ubuntu/build/payload/app/sprintforge-<V>.tar`
  (members have no top folder; `pack_app` fixes owners, modes and times).
- `dist` builds the box web page (`build_dist.py`, with `VITE_SF_BOX=1`) into the export, scrubs it and re-tars.
  If you built the page separately with `py -3.12 deploy/ubuntu/build_dist.py --out FOLDER`, pass
  `--dist-from FOLDER` instead of rebuilding.
- `build_dist.py --baseline-dist FOLDER` reuses an earlier verified dist for the demo assets and skips the
  model capture. Inferred from the deploy analysis: the 2026-11-10 releases were built that way, from a dist kept
  outside the repository. On a laptop without the models, expect to need it (TO CONFIRM with Pat).
- `scrub` must report no findings.
- Before building: run the test suites in CONTRIBUTING.md and record the results with the commit hash.

## 5. Transfer and activate (server)

**Which path to use.** Prefer a path that has really installed a release on this server:

1. **Until the handover, ask Pat.** Every server install recorded in `benchmarks/server/history.jsonl` went
   through Pat's Courier and release kit (section 1). Neither is handed over.
2. **With the SPRINTFORGE USB stick**, use the stick's installer (`python -m sfsetup`, section 8). It unpacks the
   app, creates the two links described below, writes `state/version` and runs the self-test itself (from source:
   `deploy/ubuntu/sfsetup/install.py`, `_install_app` and `_link_dir`). STATUS.md records stick installs on this
   machine up to 2026.10.19-1, before it became the class server.
3. **Otherwise, the SSH steps below.** They are the next team's documented path, and they are **PROVISIONAL: not
   rehearsed on the server.** Nobody has run them end to end on the class server yet. Rehearse them once with an
   invented exam, outside an exam day, and record the result (section 9) before relying on them. Owner: TO ASSIGN.

**Why the links matter (from source).** The archive leaves out `upstream/models/` and `upstream/data/`
(`deploy/ubuntu/build_usb.py`, the `DENY` list). The installer links both into every release it unpacks:
`app/<V>/upstream/models` points at `$SF_HOME/models/upstream` and `app/<V>/upstream/data` points at
`$SF_HOME/data/upstream` (`_install_app`). The MuseTalk backend reads its weights from `./models/` and its avatars
from `./data/avatars/<id>` relative to the release (`upstream/src/avatars/musetalk/avatar.py`, `load_avatar`).
`sprintforge rollback --to` only moves `app/current`; it creates no links. A release unpacked by hand without them
starts with no models and no Professor Duke avatar.

From the laptop, after section 4 (PowerShell; write the hash down):

```text
Get-FileHash -Algorithm SHA256 deploy/ubuntu/build/payload/app/sprintforge-V.tar
scp deploy/ubuntu/build/payload/app/sprintforge-V.tar TEAM_ACCOUNT@SERVER:~/
ssh TEAM_ACCOUNT@SERVER
```

(TEAM_ACCOUNT and SERVER are the team account and the server address from section 2; `docs/process/stages/04-deploy/references/room-2011-server.md`
section 2 has the login line.) Then on the server, one block at a time. **Stop at the first step that does not
give the expected result**, and leave `app/current` where it is:

```text
sha256sum ~/sprintforge-V.tar
sprintforge rollback --list
readlink ~/sprintforge/app/current/upstream/models
readlink ~/sprintforge/app/current/upstream/data
```

- `sha256sum` must print exactly the hash from `Get-FileHash` (the case of the letters aside). If it differs, the
  copy is damaged: delete it and copy again.
- `rollback --list` marks the running release with `*`. Write it down; it is the one to go back to.
- The two `readlink` lines show how the running release is linked. The installer writes
  `../../../models/upstream` and `../../../data/upstream`. If either prints something else, or nothing, stop and
  ask (TO CONFIRM how that release was installed); do not guess a target.

```text
mkdir ~/sprintforge/app/V
tar -xf ~/sprintforge-V.tar -C ~/sprintforge/app/V
cd ~/sprintforge/app/V/upstream
ls -la
```

- `mkdir` must make a **new** folder. If it says the folder exists, stop: never unpack over an existing release.
- `ls -la` shows whether the archive brought `models` or `data` folders of its own. An **empty** one may be
  removed with `rmdir models` or `rmdir data` (`rmdir` refuses a folder that is not empty). If either holds
  files, stop and ask.

Still in `~/sprintforge/app/V/upstream`, make the two links exactly as the installer does, then check that they
resolve to the shared weights and avatars **before** anything switches:

```text
ln -sT ../../../models/upstream models
ln -sT ../../../data/upstream data
cd ~
ls -d ~/sprintforge/app/V/upstream/models/musetalk ~/sprintforge/app/V/upstream/models/sd-vae-ft-mse
ls -d ~/sprintforge/app/V/upstream/data/avatars/prof_duke_mt
ls ~/sprintforge/app/current/upstream/data/avatars
ls ~/sprintforge/app/V/upstream/data/avatars
```

- `ln -sT` refuses to write into an existing folder, so a mistake fails loudly instead of nesting a link.
- Every `ls -d` must list its path with no "No such file or directory". `musetalk` and `sd-vae-ft-mse` are the
  MuseTalk weights (from source: the `./models/` paths in `upstream/src/avatars/musetalk/`); `prof_duke_mt` is the
  avatar the Professor Duke persona uses on the server (`controller/tests/test_catalog_persona_box.py`).
- The last two `ls` lines must print the same avatar list: both releases now read the same shared folder.

Only then switch, and start:

```text
sprintforge stop
sprintforge rollback --to V
sprintforge start
```

- `rollback --to V` flips `app/current` to the new folder in one atomic rename. The systemd units start from
  `app/current`, so the next start uses it.
- Then section 7 (verify). If anything there fails, roll back to the release you wrote down.
- The database schema is migrated by the gateway on its first start (`controller/db.py migrate`, called from
  `gateway.py` prepare_database), so no separate database step is needed for a release that only adds a
  migration (from source; the kit's `--prepare-database` did this earlier and also checked it).
- **Not covered by this path** (TO CONFIRM with Pat what the kit did for each): a change to Python dependencies
  (the venvs under `~/sprintforge/venvs/`), to models or Ollama, to the systemd unit templates in
  `deploy/ubuntu/systemd/`, and the `state/version` file (rollback does not write it, so `sprintforge version`
  can show the old number; trust `sprintforge status`). Any of those needs the USB installer (section 8) or the
  kit's steps written down first.
- Delete the uploaded tar from the home folder afterwards; the unpacked copy is the release.

## 6. Grader files

From source (`deploy/project/install.sh`). Once per release, on the server:

```text
sh ~/sprintforge/app/current/deploy/project/install.sh
```

It copies `start.sh`, `stop.sh` and README.md into `~/project`, sets the execute bit, and keeps any different
older copy as `NAME.bak-<timestamp>`. No sudo. Copying with scp from Windows also works, but then run
`chmod 755 ~/project/start.sh ~/project/stop.sh` on the server.

## 7. Verify, and roll back

On the server, in this order (from source, `controller/sfctl.py`):

```text
sprintforge status
sprintforge doctor
sprintforge selftest
```

- `status`: every unit active, the new version on the app line.
- `doctor`: exit 0; any FAIL counts.
- `selftest`: exit 0. It runs a short typed exam against the kiosk listener and measures frames per second and the
  first frame. It is a self-test only: it does not prove that a person heard the examiner or that a spoken answer
  worked. **A person in the room must run one spoken exam from a laptop** before the release is called deployed,
  and record the date and result in `docs/process/stages/04-deploy/output/`. For the first release after the
  Sprint 4 merge, run the full list in section 10.
- Then the grader sequence (section 2).

Roll back:

```text
sprintforge stop
sprintforge rollback --to PREVIOUS
sprintforge start
```

`sprintforge rollback` with no `--to` picks the newest older release. A release from before 2026-11-09 needs
`--legacy-ports` and moves the station into Team7's ports; treat that as a short emergency step
(`deploy/ubuntu/CONTRACT.md`, "Rollback caveat"). Data and venvs are unchanged by a rollback, so a database that a
newer release migrated stays migrated (inferred: an older release ignores tables it does not know, but has not
been tested against a newer schema).

## 8. Fresh server or disaster recovery

What a clone of this repository does **not** contain (from source, `docs/team/STATUS.md` "Operational limits": "A
clone is not a complete offline installer"). The next sentence there, "The update route needs the supported existing
SPRINTFORGE stick", predates the SSH update in section 5: for an **update** of a server that is already installed,
use section 5 (PROVISIONAL). The stick, or the staging tree, is still what a **fresh** server needs:

| Payload | Where its list is | Where the copy is | Needs internet to fetch again |
|---|---|---|---|
| Python wheels for the backend, gateway and tts venvs | `deploy/ubuntu/download_manifest.json` (wheelhouse-*) | The USB stick image and the server's venvs | Yes: the wheels step reaches PyPI and download.pytorch.org |
| Models (MuseTalk, sd-vae, whisper, Qwen3-TTS, Parakeet and others) | `download_manifest.json`, plus the laptop's own caches for Kokoro, Wav2Lip, s3fd, faster-whisper | The staging tree and the stick | Yes (Hugging Face) |
| Ollama runtime and llama3.2 | `download_manifest.json` (ollama-runtime) and the laptop's Ollama store | The staging tree and the stick | Yes (GitHub release, Ollama) |
| python-build-standalone 3.11 and uv | `download_manifest.json` | The staging tree and the stick | Yes (GitHub releases) |
| Professor Duke avatars and pre-rendered clips | built on a GPU laptop; the clip builder is not in git ([admin-guide.md](admin-guide.md) section 8) | The stick and the server data folder | Needs a GPU, not the internet |
| The release kit | not in git | Pat's laptop | n/a |

- The **staging tree** is a folder outside the repository (`--stage-dir`, `SF_STAGE_DIR`, default a sibling folder
  named sf-stage next to the clone). `py -3.12 deploy/ubuntu/build_usb.py downloads` prints which items are
  staged; `py -3.12 deploy/ubuntu/build_usb.py estimate` prints the payload and installed size per tier against
  the 40 GB budget. Several manifest rows were still "pending" when the manifest was last updated (2026-10-14).
- The **USB stick** carries the full offline installer: "Launch this" runs the stick's setup, which runs
  `python -m sfsetup` (`deploy/ubuntu/sfsetup/`): plan, install the venvs, units and the `sprintforge` command,
  then a self-test. The 2026-10-26 procedure for it is in `docs/team/BOX-UPDATE-2026-10-26.md` (dated).
- **The stick, or an archive of the staging tree, must be physically handed over** to the next team, with a note
  of who holds it. Without one of them a fresh server needs internet on a laptop and several hours of downloads.
  Holder: TO ASSIGN. Its last verified contents: TO CONFIRM.
- Root steps a fresh server may need (the NVIDIA driver only, since 2026-10-19) go to the server administrator
  (`deploy/ubuntu/CONTRACT.md` section 10e).

## 9. After every deploy

- Record the release, date, commands, `selftest` result and the in-room spoken check in
  `docs/process/stages/04-deploy/output/`, labelled seen on server, self-test only or laptop only.
- Update `docs/team/STATUS.md` with the same labels.
- Check [known-issues.md](known-issues.md) for anything the release fixed or reopened.

## 10. Server checks still owed after the Sprint 4 merge

From the final Codex council review of the Sprint 4 handover branch (2026-11-24). **None of these has been done
yet**; everything in the Sprint 4 PR is laptop only until they are. Use invented exams and invented student data
only, and record each result with its date, release and label (seen on server, or server self-test only) in
`docs/process/stages/04-deploy/output/`. Owner: TO ASSIGN.

1. **Activation and rollback with the exact archive** (section 5, which is provisional until this passes): the
   archive hash on the laptop and the server, both model and avatar links resolving, `sprintforge rollback --list`
   showing the new release active, `sprintforge doctor` and `sprintforge selftest` passing, the grader sequence
   (`~/project/start.sh`, an exam, `~/project/stop.sh`), then a rollback to the previous release and back with the
   same checks.
2. **One invented exam from a real laptop on the lab Wi-Fi**, once with a freshly loaded page and once with a page
   the browser cached from the previous release: hold to talk, hands-free, redo, the answer and session time
   limits, a reconnect, and a reply lost on the network. Then, as the professor, play back each answer and check
   that the recording and the database copy sit under the right question, including an attempt started before
   the upgrade.
3. **Listen to the examiner** with a written follow-up and a generated one: no praise or grade words, and no
   judgment phrased as a question ([known-issues.md](known-issues.md) KI-26).
4. **The hands-free speech gate** with a student who speaks at once and with steady room noise. In the review's
   synthetic check (laptop only), a steady input at RMS 0.10 started the gate as if it were speech, so steady noise
   is the case to watch. Keep the 2 s end-of-turn silence (`endSilenceMs` 2000) while testing.
