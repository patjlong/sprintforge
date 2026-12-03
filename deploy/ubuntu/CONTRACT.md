# SprintForge Sprint 2: box contract (2026-10-13)

## Class server update (the server administrator's Server Guide V2, 2026-11-09)

The box is now the shared class server at 192.0.2.254 in Room 2011, reached over SSH from laptops on the lab
Wi-Fi. Each team owns a 100-port range: SprintForge has **8600-8699**. Team7 has 8400-8499, which held our old
8443 and 8444. From release 2026.11.09 on:

- The box profile listens on **8600/tcp** (sf-edge HTTPS, the only LAN listener) and **127.0.0.1:8699** (kiosk).
  WebRTC media uses **UDP 8601-8698**. The UDP choice is our reading of "stay inside your range" and is
  **pending the server administrator's confirmation**. laptop8g, the laptop and dev keep 8443, 8444 and 50000-50199.
- `SF_EDGE_PORT`, `SF_KIOSK_PORT`, `SF_UDP_MIN` and `SF_UDP_MAX` in `$SF_HOME/env` set them. sfsetup writes them
  for the box profile. edge.py, sfctl, selftest.py and aioice_patch.py read the same variables, with the same
  per-profile defaults (`controller/station_ports.py`, `deploy/ubuntu/sfsetup/ports.py`). `sf-edge.service`
  names no port.
- `sprintforge start` moves an env file written before 2026-11-09 (profile box, no port named, UDP still
  50000-50199) into the range once and restarts the station. A port the file already names is kept.
- Setup refuses at PLAN when a port in the new set is busy and the installed SprintForge never used it.
- **Rollback caveat.** A release from before the range (2026.11.09-1 and older, no `controller/station_ports.py`)
  has an edge that ignores `SF_EDGE_PORT`/`SF_KIOSK_PORT` and always listens on 8443/8444, while its sfctl reads
  them. Rolled back onto a migrated env file, its sfctl would check 8600/8699 and never see the edge come up.
  `sprintforge rollback` therefore refuses such a target while the env file names other ports.
  `sprintforge rollback --legacy-ports` goes ahead: it removes the two port lines (the old file is kept as
  `env.prev-<utc>`) and warns that the station now listens on 8443/8444, inside Team7's range. UDP stays in
  8601-8698, because the older aioice_patch.py already reads `SF_UDP_MIN`/`SF_UDP_MAX`. Rolling forward again
  moves the station back into 8600-8699 on its first start. Treat a legacy rollback on the class server as a
  short emergency step.
- Graders run `~/project/start.sh` and `~/project/stop.sh` and read `~/project/README.md` (`deploy/project/`).
  These wrap `sprintforge start|stop`. The runtime itself stays in `~/sprintforge`; that this satisfies "your
  solution lives in ~/project" is inferred and is a question for the server administrator. There is no compose.yaml or container
  image either, so the "hand in an image" requirement is open with him too. Install the three files with
  `sh ~/sprintforge/app/current/deploy/project/install.sh` (no sudo) or copy them with scp.
- Loopback-only internal ports (38100, 38110, 38130, 11535) are unchanged and sit outside the range. Moving them
  is a question for the server administrator.

## Desktop access update (Pat's USB feedback, 2026-10-20)

Setup installs SprintForge Student and SprintForge Professor shortcuts on the team
desktop and application menu. They invoke `sprintforge open student|professor`, which
starts the station if needed and opens separate browser profiles. Professor uses
the existing shared professor credential for this sprint. A private 0600 local
handoff file under `$SF_HOME/browser/professor/` opens `/prof` and acquires its
cookie; no credential appears in a desktop entry or browser process arguments.
Student and unauthenticated loopback requests retain the existing access checks.
These team-local browser files are never included in diagnostics or on the stick.
The desktop and application entries are additional authorized setup writes outside
SF_HOME. Ubuntu may require Allow Launching on the desktop entry.

The stick's Update SprintForge executable is an exact alias of Launch this. Both
run the same installer, show its plan, preserve runtime data and prior releases,
and require the final health/self-test result. Closing setup early is an
interrupted run even if a separately completed self-test passes afterward.

This is the single source of truth for how the pieces fit on the Ubuntu box. Every change in Sprint 2
follows it. The approved plan is `for-sprint-2-we-optimized-graham.md` (kept with Pat's planning notes, not exported).

**Golden rule.** The Windows dev path keeps working unchanged. When a new environment variable is
unset, code behaves exactly as it did on 2026-10-01: same paths, port 11434, `llama3.2:latest`, and
Pat's laptop layout.

## 1. Profiles

`SF_PROFILE` selects the profile. If it is unset, the profile is `laptop`.

| Profile | Where it runs | What it means |
|---|---|---|
| `laptop` | Pat's Windows dev tree | Current behaviour, nothing changes. |
| `laptop8g` | Docker `ubuntu:22.04` on the laptop (RTX 3070, 8 GB) | Pre-box functional test. Wav2Lip or MuseTalk alone, plus Kokoro and llama3.2. |
| `box` | The Ubuntu box | Runs from `~/sprintforge` with user-level systemd. |

## 2. Layout on the box (`SF_HOME`, default `~/sprintforge`)

```
$SF_HOME/
  app/<version>/            one release: the allowlist export of the dev tree (controller/, config/, upstream/ code, dist/)
  app/current -> <version>  symlink; rollback flips it
  venvs/backend/            torch 2.9.1+cu128, MuseTalk + Wav2Lip, aiortc   (upstream/src/server/app.py)
  venvs/gateway/            CPU only: onnxruntime 1.27, kokoro-onnx, faster-whisper, pymupdf, av, aiohttp
  venvs/tts/                torch 2.9.1+cu128, transformers==5.15.1, faster-qwen3-tts   (flagged upgrade)
  models/                   weights. upstream/models is a symlink to $SF_HOME/models/upstream
  ollama/<ver>/bin/ollama   our own Ollama build
  ollama/models/            OLLAMA_MODELS
  data/                     SF_DATA_DIR: everything the app writes (section 4)
  tls/                      ca.crt, ca.key (0600), leaf.crt, leaf.key
  state/                    setup.json (resume), version, governor.json copy
  logs/                     service logs (metadata only, never student content)
  home/                     HOME for services (numba, hf, torch caches live under home/.cache)
```

Runtime files go in `$XDG_RUNTIME_DIR/sprintforge/`: pid files, `governor.json` and `gpu.lock`.

## 3. Ports

All ports bind to 127.0.0.1 unless the table says LAN.

| Port | Service | Bind |
|---|---|---|
| 8600/tcp on the box, 8443 elsewhere (`SF_EDGE_PORT`) | sf-edge HTTPS | **LAN** (the only LAN TCP listener) |
| 8699/tcp on the box, 8444 elsewhere (`SF_KIOSK_PORT`) | sf-edge plain HTTP, kiosk only | 127.0.0.1 |
| 38100 | sf-gateway (`controller/gateway.py`) | 127.0.0.1 |
| 38110 | sf-backend (`upstream/src/server/app.py`) | 127.0.0.1 |
| 38120 | retrieval agent | off on the box |
| 38130 | sf-tts (`controller/tts_worker.py`, flagged) | 127.0.0.1 |
| 11535 | sf-ollama on the box | 127.0.0.1 (dev laptop keeps 11434) |
| 8601-8698/udp on the box, 50000-50199 elsewhere (`SF_UDP_MIN`, `SF_UDP_MAX`) | WebRTC media | LAN IP (plus 127.0.0.1 when `SF_ICE_LOOPBACK=1`) |
| 18400-18499 | setup page (`sfsetup/uiserver.py`), only while setup runs | 127.0.0.1 |

The setup page takes a free port in its range. Every request needs that run's random key (`?k=`), the
browser is opened with a one-time ticket (`?t=`) so the key never sits on a command line, and the Host
header must be `127.0.0.1` or `localhost`. Added 2026-10-15.

## 4. Environment variables

| Variable | Default when unset | Meaning |
|---|---|---|
| `SF_PROFILE` | `laptop` | Profile from section 1. |
| `SF_HOME` | (unset) | Box root. Only setup and sfctl use it. |
| `SF_DATA_DIR` | (unset) = legacy paths under ROOT | All mutable state. When set: `banks/`, `sessions/` (interview sessions), `interview-config.json`, `courses.json`, `avatars/` (runtime-built avatars), `materials/`, `tts-cache/`, `clips/`. Seeded from the app's `config/` samples on first use, and never overwritten. |
| `SF_MODELS_JSON` | `ROOT/config/models.json` | Model registry file (section 5). |
| `SF_OLLAMA_URL` | value in models.json | Overrides the Ollama URL. |
| `SF_BACKEND_URL` | `http://127.0.0.1:38110` | Gateway → backend. |
| `SF_GATEWAY_URL` | `http://127.0.0.1:38100` | Edge → gateway. |
| `SF_BACKEND_PYTHON` | dev: `upstream/.venv/Scripts/python.exe` (Windows) or `bin/python` | Used for avatar builds. |
| `SF_LAN_IP` | auto: IP of the default route | The aioice patch pins host candidates to this IP. |
| `SF_EDGE_PORT`, `SF_KIOSK_PORT` | box: 8600, 8699; otherwise 8443, 8444 | The edge's LAN HTTPS and loopback kiosk ports (2026-11-09). edge.py, sfctl and selftest.py read them. |
| `SF_UDP_MIN`, `SF_UDP_MAX` | box: 8601, 8698; otherwise 50000, 50199 | aioice port range on the box. With the profile at `laptop`, no patch is applied. |
| `SF_ICE_LOOPBACK` | 0 | 1 = also offer 127.0.0.1 candidates (kiosk, or the box offline). |
| `SF_TLS_DIR` | `$SF_HOME/tls` | Where the edge looks for certs. |
| `SF_PROF_TOKEN_FILE` | `$XDG_RUNTIME_DIR/sprintforge/prof-token` | Per-launch professor token. It is never written to the stick. |
| `SF_CLIPS_DIR` | `$SF_DATA_DIR/clips` or `ROOT/runtime/clips` | Pre-rendered clip cache (section 7). |

**Set in every unit:**
- Paths and caches: `HOME=$SF_HOME/home`, `XDG_CACHE_HOME`, `NUMBA_CACHE_DIR`, `HF_HOME`, `TORCH_HOME`
- Offline: `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`
- Python: `PYTHONUTF8=1`

## 5. `config/models.json` (model registry)

```json
{
  "schema": 1,
  "ollama_url": "http://127.0.0.1:11434",
  "live_model": "llama3.2:latest",
  "fallback_model": "llama3.2:latest",
  "embed_model": "nomic-embed-text:latest",
  "think": false,
  "num_ctx": 8192,
  "send_keep_alive": "20m",
  "router": {
    "llama3.2:latest": {"abstain_below": 0.45, "min_coverage": 0.5},
    "qwen3:4b-instruct-2507-q4_K_M": {"abstain_below": 0.6, "min_coverage": 0.5}
  }
}
```

- The keys `abstain_below` and `min_coverage` mirror the current globals (`gateway.py:205-207`), and
  the current values are kept for llama3.2. qwen3 gets a stricter starting value because its eval
  is pending.
- **Box override** `config/models.box.json` changes:
  - `ollama_url` to `http://127.0.0.1:11535`
  - `send_keep_alive` to `null`, so no keep_alive is sent per request (the Ollama unit uses `OLLAMA_KEEP_ALIVE=-1`)
  - num_ctx is not sent per request either (the unit uses `OLLAMA_CONTEXT_LENGTH=8192`)
- Optional key `thinking_models` (a list of tags). `think` is sent only on box-like profiles or for tags in that list, so the laptop's llama3.2 bodies stay exactly as they were on 2026-10-01.
- `controller/ollama_client.py` is the **only** module that builds Ollama request bodies or URLs. It
  reads models.json once, applies the box override when `SF_PROFILE=box`, and applies `SF_OLLAMA_URL` last.

## 6. Backend additions (`upstream/src/server`, `upstream/src/avatars`)

- **`POST /play_clip`** takes `{"sessionid": int, "clip": "<clip id>", "voice": "<voice id>", "interrupt": bool}` and returns `200 {"ok":true,"duration_s":float}`,
  `404 {"ok":false,"error":"no such clip"}`, or `409` if the clip is incompatible with the running avatar.
  - It loads `$SF_CLIPS_DIR/<voice>/<clip id>/` lazily: `audio16k.wav` (16 kHz mono PCM16), `frames/` (PNG or JPG)
    or `video.mp4`, and `meta.json`.
  - The clip is queued as a typed item on the **same** audio queue that `/human` echo uses, so order is kept.
  - Inference is skipped for clip frames.
  - Interrupting with `/interrupt_talk` stops a clip.
  - `voice` is the persona's voice id, for example `am_michael`. It is required in practice: a missing `voice` falls back to `default`. `interrupt` is optional, default false.
  - A clip plays only if the running backend avatar folder is the one `meta.avatar_id` names (for example `prof_duke`) or the MuseTalk-prepared copy of the same loop that `meta.render.musetalk_avatar` names (for example `prof_duke_mt`, added 2026-11-10), and its frames are the same size as that avatar's loop frames. Otherwise the result is 409 and the gateway falls back to echo.
  - The filler clip id is the literal `filler-okay` inside the voice folder; it is not a hash.
  - Voice and clip ids match `[A-Za-z0-9._-]+` on both sides.
- **`POST /is_speaking`** returns true while a clip plays or queued audio remains.
- **`POST /offer`** returns `409 {"error":"session already live"}` if another session is live (max_session 1). The slot check and the session add happen under one lock. On box-like profiles an unknown `avatar_id` is also a 409; it never falls back to the default avatar.
- **Idle loop index.** It is exposed, so idle resumes from the clip's last frame, and the crossfade
  runs 4-6 frames on every change of frame source.
- **Disclosure.** The stamp "AI-generated persona, not a real person" is boxed, readable, and
  replaces "Linly-Talker-Stream".
  - On box-like profiles (`box`, `laptop8g`) it is on unless the avatar's meta says `"disclosure": false`.
  - On the `laptop` profile it is on **only** when the avatar's meta says `"synthetic": true`, so a real person's avatar (Pat's own face) is never labelled "not a real person" (golden rule).

## 7. Clip cache (pre-rendered bank lines)

- **Clip id:** `sha256(engine|voice|model|normalized text)` as hex, first 20 characters.
- **Normalized text:** NFC, whitespace collapsed, stripped.
- **Layout:** `$SF_CLIPS_DIR/<voice_id>/<clip_id>/{audio16k.wav, frames/000000.jpg..., meta.json}`.
- **`meta.json`:** `{text, engine, voice, model, avatar_id, frames, fps:25, samples, duration_s, created, qa:{...}}`.
- **Gateway rule:** `_say(text)` hashes the text with the active persona voice. On a cache hit it calls
  `/play_clip`; otherwise it calls `/human` echo as today.
- **Follow-ups** (student-derived text) are never cached to disk.

## 8. Persona (Professor Duke)

The `config/avatars.json` entry `prof_duke`:
```json
{"id":"prof_duke","label":"Professor Duke","render":"lipsync","backend_avatar_id":"prof_duke",
 "voice_kokoro":"am_michael","voice_qwen":"aiden","disclosure":"AI-generated persona, not a real person",
 "synthetic":true}
```
- On the box, the default interview config uses `prof_duke`.
- On the laptop, the default stays as it is, and `prof_duke` is listed only when `upstream/data/avatars/prof_duke` exists.
- `set_voice` accepts either a Kokoro voice name or a persona id.

## 9. Edge (`controller/edge.py`, aiohttp)

**Student allowlist** (no token needed):
- `GET /` and the static `dist` files
- `POST /offer`, `POST /is_speaking`, `POST /interrupt_talk`
- `GET /gw/health`
- `/gw/interview/{setup,start,answer,answer_audio,repeat,end}`
- `GET /gw/catalog/avatar/{image,pixel,sprite}*`
- `GET /__sf/live/status`

**Professor routes:** every other `/gw/*` route. These need a valid professor cookie on **every** listener.
Loopback alone grants nothing: the box is shared by teams, and the kiosk port (8699 on the box) is the student station.
- The cookie is set by `GET /prof?token=<token>`, which sets an HttpOnly, Secure (except on the kiosk's plain HTTP listener), SameSite=Strict cookie and then redirects with 303 to `/?mode=live#/professor`. Since 2026-11-09 the edge accepts it **only on the kiosk listener** (127.0.0.1, the box's own browser: `sprintforge open professor` and the app window). On the HTTPS LAN listener it is always 403, so the token never reaches a laptop's URL history.
- From a laptop, `POST /prof/ticket` redeems a one-time ticket from `sprintforge prof-ticket` (single use, 60 s, this launch only) and sets the same cookie. `GET /prof/ticket` is a form to paste a ticket by hand. See `docs/launcher.md`.
- The token is random per launch and never printed. `sprintforge start` writes a new one, and clears the waiting tickets, whenever SprintForge was not running, so every cookie from an earlier launch stops working. A start while it runs keeps it. `sprintforge prof-revoke` writes a new one at once.
- Professor accounts (2026-11-10, `docs/professor-accounts.md`): `POST /prof/login` takes JSON `{username, password}` with `X-SprintForge: 1` (body at most 4 KB) and checks it against `ProfessorAccount_T` in `$SF_DATA_DIR/sprintforge.db` (`controller/prof_accounts.py`, scrypt n=2^14 r=8 p=1, constant-time compare, the same scrypt work for unknown usernames). Every failure is the same `401 Wrong username or password.`; after 5 failures per username (20 per client address) the answer is `429` with `Retry-After`, 30 s and then longer, at most 15 minutes. Success sets `sf_prof` to `v2.<account id>.<password version>.<issued>.<HMAC-SHA256 keyed from the token>` with the same flags. It ends with the token (every launch, `prof-revoke`), with a password change or disable (`sprintforge prof-passwd`, `prof-disable`), after 12 hours, and at `POST /prof/logout`. If the database cannot be opened, the login answers 503 and account cookies are refused (fail closed).
- Ticket and kiosk sign-ins, and a cookie in the older format (HMAC of the token), are **operator** sign-ins. `GET /__sf/prof/status` answers `{signed_in, reason, account, operator}`; reason is `missing`, `stale` or `unavailable`.
- On every proxied request the edge sets `X-SF-Professor`: `account:<id>`, `operator`, or `none` on student routes. A client's own `X-SF-Professor` is never forwarded. The gateway trusts it only on box-like profiles (after the internal secret check) and scopes courses, banks, materials, class lists and sessions to their owner account (`controller/ownership.py`); a request with the secret and no `X-SF-Professor` is the operator. The laptop profile treats every request as the operator.
- The seeded test account Duke / Dog (a public test credential, created once into an empty table) owns every record without an owner. It is created enabled by default (the owner's decision of 2026-11-11, `controller/prof_accounts.py` `_seed_enabled`). `SF_SEED_TEST_ACCOUNT=0` creates it disabled instead and turns an enabled Duke that still has the public password off once (meta key `test_account_off_20261111`). `sprintforge prof-disable Duke` turns it off before real student data; `sprintforge prof-enable Duke` turns it back on and it then stays on. On box-like profiles `sprintforge start` prints `Test account Duke is off. For a demo run: sprintforge prof-enable Duke` while it is disabled, and `start` and `status` print `Test professor account Duke is ON. Turn it off before real student data: sprintforge prof-disable Duke` while it is enabled.

**Internal secret (box-like profiles only; the laptop profile is unchanged):**
- `sprintforge start` writes a random secret to `$SF_INTERNAL_SECRET_FILE` (default `$XDG_RUNTIME_DIR/sprintforge/internal-secret`, mode 0600) before the services start. Every service reads it at startup.
- The edge adds `X-SF-Internal: <secret>` to every request it proxies.
- The gateway and the backend answer 403 to any request without the right header, except `GET /health`. This stops other users on the box from reaching 127.0.0.1:38100 and 38110 directly.
- The gateway adds the header on its own calls to the backend, and the backend's TTS and ASR gateway engines add it on their calls to the gateway (`/tts`, `/asr`). sfctl, the governor and doctor add it on any non-health call.
- The systemd env file hands `SF_INTERNAL_SECRET_FILE` to every unit.

**Never proxied:**
- `/human`, `/humanaudio`, `/asr`, `/record`, `/download/*`, `/set_audiotype`, `/play_clip`, `/clear_history`
- `/gw/v1/chat/completions`, `/gw/session/finalize`

**Request rules:** every POST needs the header `X-SprintForge: 1`. Bodies are buffered and forwarded
with Content-Length, `client_max_size` is 100 MB, and the upstream timeout is 200 s.

**`/__sf/live/*`** fakes the Vite launcher contract (`upstream/web/vite-plugin-sf-launcher.js:497-516`):
- `status` → `available:true`, plus gateway, backend and ollama booleans from health probes.
- `start` → `{ok:true, started:false, already_running:true}`.
- `stop` → `409 {stop_blocked:"Services are managed by systemd on the box. Use sprintforge stop."}`.

## 10. Commands (`controller/sfctl.py`)

`sprintforge start|stop|status|logs|doctor|bench|rollback|arm|explain`, and the professor account commands
`prof-add|prof-passwd|prof-disable|prof-enable|prof-list` (`docs/professor-accounts.md`).
- It wraps `systemctl --user`.
- `start` prints the student URL and how the professor signs in (no token; changed 2026-11-09).
- `doctor` starts what it needs.
- The governor (`controller/governor.py`) does profile selection at ARM (plan section "Memory fitting"). See 10b.
- Units, all `systemctl --user`, live in `deploy/ubuntu/systemd/`:
  - `sf-ollama.service`, `sf-backend.service`, `sf-gateway.service`, `sf-edge.service`
  - `sf-tts.service`, the flagged upgrade
  - `sprintforge.target`, which groups them
  - There is no sf-governor unit.

## 10b. Governor output

There is no separate unit. `sprintforge start` and `sprintforge arm` call `controller/governor.py`.

- It measures free VRAM (NVML via nvidia-ml-py if installed, otherwise `nvidia-smi --query-gpu=memory.total,memory.used`),
  Ollama `/api/ps` (`size_vram == size`), backend `/health` and gateway `/health`.
- It picks profile P0-P3 (plan table) and can restart sf-backend or sf-tts with the profile's
  environment before a session.
- It writes `$XDG_RUNTIME_DIR/sprintforge/governor.json` (or `SF_GOVERNOR_JSON`):

```json
{"schema":1,"profile":"P2","live_avatar":"wav2lip","tts":"kokoro","llm":"llama3.2:latest",
 "script_mode":false,"reason":"...","measured":{"vram_total_mib":0,"vram_free_mib":0,"ollama_full_gpu":true},"utc":"..."}
```

**How the gateway uses it:**
- It reads `governor.json` at `/interview/start`. If the file is absent (laptop), it uses defaults.
- If `script_mode` is true: no live LLM. It plays cached clips, or echoes bank text, and moves on.
  Answers are still transcribed.
- During an exam, the gateway itself flips to script mode at the next question boundary on backend
  failure, CUDA OOM in a log, or `/health` fail. It records the switch in the session metadata.

## 10c. Stick manifest (`setup/manifest.json`)

```json
{"schema":1,"app_version":"2026.10.17-1","built_utc":"...","commits":{"root":"...","upstream":"..."},
 "items":[{"id":"wheels-backend","kind":"wheelhouse","tier":"floor","target":"venvs/backend",
           "files":[{"path":"payload/wheels/backend/torch-...whl","size":0,"sha256":"...",
                     "parts":[{"path":"...part000","size":0,"sha256":"..."}]}],
           "network_fallback":{"index_url":"https://download.pytorch.org/whl/cu128"}}]}
```

- **`kind`** is one of `tool | wheelhouse | ollama-runtime | ollama-model | model | avatar | clips | app`.
- **`tier`** is `floor` or `upgrade`.
- **Paths** are relative to the stick root, forward slashes, ASCII.
- **`parts`** is present only for files over 3.9 GiB. Rejoin by concatenating the parts in order, then
  verify the whole-file sha256.
- **`network_fallback`** may be null. If present it holds `url`+`sha256`, an `index_url` (pip), or an
  `ollama_pull` tag.

## 10d. Dist build

`python deploy/ubuntu/build_dist.py --out <dir> [--persona prof_duke]` builds the web `dist/` for the
box. It runs `npm run build` with `CONFIG_FILE=config_poc.yaml`.

- `public/demo` and `public/avatars` contain ONLY Duke assets: the `prof_duke` still, the duke-dog pixel
  and puppet, and the shadow silhouette.
- The brainstorm console is excluded.
- It exits non-zero if any private marker appears in the output (the same terms as the scrub test).

## 10e. Box facts update (the server administrator in class, 2026-10-13); these override earlier assumptions

Source: the server administrator in class, 2026-10-13 (team notes).

- **OS.** Ubuntu **26.04** (the server administrator was not fully sure; the probe confirms it).
  - Never assume jammy.
  - The setup program must run on whatever system `python3` the box has. That is likely 3.13 or 3.14, so use stdlib only and no modules removed since 3.11.
  - Our own Python stays python-build-standalone 3.11.
- **Desktop.** A **GUI desktop** is installed; the box is not headless.
  - Kiosk is simply the team session's own browser opened at `http://127.0.0.1:8699/?mode=live#/student` (8444 before 2026-11-09).
  - Do not install Xorg, openbox or Chrome.
  - localhost is a secure context, so the mic works with no certificate import.
- **Team profile.** Each team has a **profile**: user = group name, password from the server administrator, which teams must **not** change. **Do not assume sudo.**
  - The server administrator is present at installs and pre-installs "foundational" software.
  - Root steps become a short list to hand him: the driver (if missing) and the apt packages. The setup skips them cleanly when they are already satisfied, and it never needs sudo when they are.
  - **Since 2026-10-19 (Pat: avoid sudo where possible):** the only root step a normal install can need is the NVIDIA driver when it is missing. The apt packages (zstd, sox, build-essential), linger through sudo and the ufw rules for LAN laptops are optional: setup leaves them alone, never asks for a password for them, and never lists them as pending. They become a note in the report. `--with-optional-root-steps` brings back the old behavior. (The sentence that used to follow, that linger still turns on when `loginctl --no-ask-password` allows it, was superseded the same day by the council line below.)
  - **Since 2026-10-19:** on a first install (no `app/current` yet), a busy SprintForge TCP port belongs to another program on the shared box. PLAN refuses with "Port N is already used by another program" before anything is written (`refused-ports`, exit 1). Before this change, setup installed and then failed at the health check.
  - Linger may be unavailable. Without it, services run while the team is logged in, and `sprintforge start` works from the desktop session.
  - **Since 2026-10-19 (council, before the first install at 11:30):**
    - Setup never uses sudo by default. Only `--use-sudo` lets it, and then only for a root step that is missing and that this user can run through sudo. Without the flag a missing driver is PENDING, and the box owner gets the exact commands.
    - Linger is opt-in: it turns on only with `--with-optional-root-steps`. Without it SprintForge stops when the team logs out, which frees the GPU for the other teams.
    - Every SprintForge service unit (`sf-ollama`, `sf-backend`, `sf-gateway`, `sf-edge`, `sf-tts`; not `sf-diag@`) has `StartLimitIntervalSec=600` and `StartLimitBurst=5`. A unit whose port another team takes stops restarting after 5 starts in 10 minutes, stays failed (`start-limit-hit`), and its `OnFailure=` crash bundle fires. The limit also counts manual `sprintforge start` runs: after 5 in 10 minutes `systemctl --user reset-failed` clears it (START-HERE says so; `sprintforge start` does not run it yet).
- **Quota: 80 GB per team, for everything, including future recordings.**
  - Installed footprint budget: **at most 40 GB**.
  - There is **no full staging copy** on the box. Verify each payload item on the stick (sha256), then write it once to its final place. Rejoin split files straight into the final place.
  - Delete transient files (wheelhouse extraction temp, tar temp) as soon as each step finishes.
  - Report the footprint (`du -s`) and the remaining quota (`quota -s` when available, else `df` on `$HOME`) in the install report.
- **Network.** Internet is available on the box. Next week the box moves to room 2011, and teams connect by Ethernet (LAN HTTPS path).
- **Hardware.** A webcam is attached to the box.
- **Install-time constants.** The install writes these into the env file once:
  - `SF_LAN_IP`: the default-route IP, so aioice, tls_ca and the URLs agree.
  - `SF_ICE_LOOPBACK=1` when a desktop exists.
  - `NO_PROXY=127.0.0.1,localhost` and `no_proxy=127.0.0.1,localhost`.
- **TLS.**
  - The CA's NameConstraints permit the LAN subnet of `SF_LAN_IP` (for example a /24), the hostname, `localhost` and `127.0.0.1`, so a DHCP change inside the subnet does not need a new CA.
  - The edge's ExecStartPre only issues a leaf and never replaces the CA.
  - Setup makes the first CA at install (`tls_ca.py init`, which keeps a valid CA) and copies `ca.crt` plus the import and removal lines to the report. After install, only `sprintforge start` may create a new CA, and it then prints the Windows import and removal lines. (Clarified 2026-10-15.)
- **Profiles.** `config/models.box.json` applies to every box-like profile (`box` and `laptop8g`) in every reader: ollama_client, sfctl, the governor and preload.
- **Governor.** The governor never writes P3 just because services are still starting. It waits for `/health` (with a timeout). If they never come up, it exits non-zero and leaves the previous `governor.json` in place, with a "run sprintforge arm" hint.

## 10f. Field kit: diagnostics, feedback, and the trip back to the laptop (Pat, 2026-10-15)

Pat's ask: the stick captures every failure and its own screenshots on the box, testers leave feedback with a
screenshot from inside the prototype, and when the stick goes back into the laptop it is a full diagnostic that
the team can fix from on the laptop. Then the next stick pass installs the fixes as an update.

**Where things live**

| What | Box (always written first) | Stick (when it is mounted and writable) |
|---|---|---|
| Setup run report | `$SF_HOME/reports/<run>/` only when the stick is missing | `<stick>/reports/<run>/` (existing `Report`) |
| Diagnostic bundle | `$SF_HOME/diag/pending/<bundle>/` | `<stick>/reports/diag/<bundle>/` |
| Feedback item | `$SF_DATA_DIR/feedback/<item>/` | `<stick>/reports/feedback/<item>/` |

- `<run>` and `<bundle>` are `<host>-<UTC stamp>` (as `Report.name`), plus `-<reason>` for bundles. `<item>` is
  `<UTC stamp>-<6 hex>`.
- The stick is found by label `SPRINTFORGE` (`util.label_mounts`, which asks findmnt), then under
  `/run/media/<user>/SPRINTFORGE` on Ubuntu 26.04 (older releases: `/media/<user>/SPRINTFORGE`). Each guessed folder
  counts only when it is a mount point (`os.path.ismount`), so a leftover empty folder is never taken for the stick.
  Never by guessing other mounts. (The VM test of 2026-10-15 showed that Ubuntu 26.04's udisks2 2.10 mounts under
  `/run/media/<user>`.)
- Whenever the stick is present (any setup run, `setup.sh --collect`, `sprintforge collect`), everything in
  `$SF_HOME/diag/pending/` and every feedback item not yet copied is copied to the stick. A copy is marked
  `.copied-to-stick` on the box side. Nothing is ever deleted on either side.

**Diagnostic bundle** (`sfsetup/diag.py`, stdlib only, never raises into its caller):
- `summary.json`: `schema:1`, `kind` (`setup-failed`, `setup-ok`, `setup-pending`, `collect`, `crash`), reason,
  app version, sfsetup version, profile, phase reached, exit code, UTC times, host label.
- `system.txt`: OS, kernel, python, `nvidia-smi` (query plus plain), `df -h $HOME`, `quota -s` when present,
  memory, GPU processes as totals only (never other users' cmdlines).
- `services.txt` and `logs/<unit>.log`: the last 400 lines of each SprintForge unit or supervisor log, after the
  access-log request lines are dropped (HTTP request lines with a status below 500: aiohttp's access log from the
  backend and the edge's own `sf.edge METHOD /path STATUS Nms` lines; a 5xx request line stays, it is an error). Up to
  4000 lines are read so 400 useful ones remain. How many were dropped is in each block's header and in summary.json
  `access_lines_dropped` (per log file).
- `doctor.txt`: the last doctor output when one exists.
- `events.jsonl`: the setup page event history. `setup-page.html`: a self-contained replay of the setup page
  (the real page from `uipage.py` with the events embedded, no server needed), so the laptop sees exactly what
  the box showed.
- `screens/*.png`: best-effort headless screenshots made on the box. Use `firefox --headless --screenshot` or
  `chromium/google-chrome --headless=new --screenshot` when one exists, of `setup-page.html` and of the kiosk
  student page at `http://127.0.0.1:8699/?mode=live#/student` (idle, no session). A snap browser cannot write to
  the stick: render into a folder under `$HOME` and copy. Skip silently when no browser works. **No desktop
  screenshots**: GNOME on Wayland blocks them, and the desktop can show other teams' windows.
- Every text file goes through the report scrub: home path to `~`, user name to `$USER`, plus `token=`, `k=`
  and `t=` query values to `<hidden>`. Never copy `prof-token`, `internal-secret`, `tls/*.key`, the env file's
  secret values, `~/.cache`, sessions, banks or any student text.

**Feedback item** (edge route, box-like profiles only):
- `POST /__sf/feedback` on every edge listener. It needs `X-SprintForge: 1` and is on when `SF_FEEDBACK` is not `0`
  (the box env file sets `SF_FEEDBACK=1` for Sprint 2).
- The JSON body is at most 12 MB:
  - `text` (at most 5000 characters)
  - `category` (`bug`, `looks-wrong`, `idea`, `other`)
  - `view` (`student`, `professor`, `setup`)
  - `screenshot_png` (optional base64 PNG, at most 10 MB decoded, PNG magic checked)
  - `context` (an object of at most 64 KB: route, viewport, user agent, app version, recent client errors, media stats)
- Limit: 60 items per hour per edge process. It returns `{"ok":true,"id":...,"saved_to":["box","stick"]}`.
- The edge writes `feedback.json` (the body without the PNG, plus `received_utc`, `listener`, `app_version`,
  `governor_profile`) and `screenshot.png`, then copies the item to the stick when it is mounted.
- `GET /__sf/live/status` adds `"feedback": true|false`. The web UI shows its Feedback button **only** when that
  is true. On the laptop (Vite, no edge) the field is absent, so the laptop UI is unchanged (golden rule).
- **Student text, a stated exception (Pat, 2026-10-15):** a feedback screenshot shows what was on the screen,
  which can include exam text. Feedback is a tester tool: use it only with test sessions, never during a real
  student's exam. The form says so, the screenshot is a checkbox (default on), and `SF_FEEDBACK=0` turns the
  button off for the review or any real use. The automatic diagnostic bundles keep the no-student-text rule
  without exception.

**Runtime crash capture:** the foreground supervisor (`units.Supervisor`) writes a `crash` bundle when a unit
exits unexpectedly. Under systemd each unit has `OnFailure=sf-diag@%n.service`, which runs `sprintforge collect --crash %i`.
That run has no exit code of its own, so it reads the failed unit's state (best effort) with
`systemctl --user show -p Result -p ExecMainStatus -p ExecMainCode UNIT` into summary.json `unit_result`, and fills
`exit_code` from `ExecMainStatus` when the unit exited (`ExecMainCode` 1). For a signal (2 or 3) `exit_code` stays null
and `unit_result` carries the signal number.
**Restart policy:** every service unit has `Restart=always` (changed from `on-failure`, 2026-10-15). systemd counts a
SIGTERM from outside as a clean stop, so `on-failure` never restarted a service that was killed that way and it went
down silently. `sprintforge stop` uses `systemctl stop`, which never triggers a restart. An outside SIGTERM now restarts the
unit; it is still not a "failure" to systemd, so it makes no crash bundle (a real failure does).

**Commands**
- `sprintforge collect [--to DIR] [--crash UNIT]` makes a bundle and copies everything pending to the stick.
- `setup.sh --collect` (`python3 -m sfsetup collect`, stdlib only) does the same and works even when the install is
  broken or half done.
- On the stick, `SprintForge-Collect` (the same launcher source built with `-DSF_COLLECT`) is the double-click
  for it. Setup also makes a `setup-failed` or `setup-pending` bundle on those exits, and a light `setup-ok` bundle
  after a clean run.

**On the laptop** (`deploy/ubuntu/field_intake.py`, Windows and Linux, stdlib only):
- It reads `<stick>/reports/` and copies it to the laptop's staging tree, `sf-stage\field-reports\<UTC stamp>\` (never
  into personal notes or the dev tree).
- There it writes `index.html` (dark JMU purple and gold; failures first; feedback with inline screenshots;
  links to each setup-page replay; doctor PASS/FAIL tables) and `FIX-LIST.md`, one item per problem with
  its evidence paths, to work through.
- It writes `<stick>/reports/.intake/<stamp>.json`, listing what was read. It never deletes or edits anything
  on the stick.

**Live bridge (deferred; needs Pat's go and the server administrator's OK):**
- Pat's laptop (ASUS GA503QR, AMD) has no Thunderbolt or USB4, so a USB-C to USB-C cable gives no network. The
  cable option is his USB Gigabit Ethernet adapter to a free box Ethernet port, or the room 2011 LAN.
- The design keeps every remote action inside the app: a professor-authenticated edge route that hands out
  diagnostic bundles, and accepts **signed** update bundles built by `build_usb.py` (key pinned from the stick
  at install), with rollback. No shell, no sshd, no remote command runner.
- Not built until both approvals are recorded.

## 10g. The "Launch this" flow on the box (Pat, 2026-10-15)

Pat's words, condensed: unplug the stick from the laptop, plug it into the box, log in as the team, open the
stick, and double-click the file with the pixel Duke Dog icon named "Launch this". That opens the setup page.
The page checks what the box already has, installs or configures what is missing to bring the box to the stick's
version, then runs an automatic headless test. Any failure is saved to the stick, and the page says to eject the
stick and bring it back to Pat's laptop. When everything passes, the page says Complete and opens the
prototype. The team uses it and leaves feedback. When they are done, "Save to USB" writes everything to the stick
so it can be ejected safely and taken back to the laptop for the next pass.

**Stick root (what a person sees)**
- `Launch this`: the launcher (`stick/launcher/sprintforge-setup.c`, default build). It replaces the name
  `SprintForge-Setup`.
- `Save logs to USB`: the same source built with `-DSF_COLLECT`. It is the fallback when the page is gone or the
  install is broken. It replaces the name `SprintForge-Collect`.
- `START-HERE.txt`, `setup.sh`, `probe.sh`, `probe.py` and the folders stay as they are.
- On a stick that has older names, the builder moves the obsolete root files into `_old/` on the stick. It never
  deletes them.

**Icons**
- Source: the 64x64 neutral frame of `config/avatars/duke-dog-pixel/sheet.png`, scaled nearest-neighbor.
- **The drive gets the icon from the first plug-in:** the stick root carries `.VolumeIcon.png` (256 px),
  `.VolumeIcon.ico` (16/32/48/256) and `autorun.inf` (`[autorun]`, `icon=.VolumeIcon.ico`, `label=SprintForge`).
  GVfs reads these for the mounted drive's icon. This is unverified on Ubuntu 26.04 until the box shows it.
- **A file icon is per account, from the second plug-in:** GNOME Files cannot show a custom icon for a file on a
  stick by itself. After the first successful run, setup copies the icon to `$SF_HOME/share/sprintforge.png`
  and runs `gio set "<stick>/Launch this" metadata::custom-icon file://$SF_HOME/share/sprintforge.png`.
  GVfs keeps that per stick (by filesystem UUID) for this account. It is best effort and silent on failure.
  It is the one stated write outside `$SF_HOME`: GNOME's own metadata store for that icon.

**Working directory:** the launcher `chdir`s to `$HOME` before it opens the terminal, and `setup.sh` does
`cd "$HOME"` after it finds its own folder. Then nothing keeps the stick busy, and Eject works while
SprintForge runs.

**Setup page steps (in order):** check, plan, copy, setup, owner, health, **selftest** (new), launch.

**Selftest step**
- The page label is "Self-test", with the line "A short exam runs by itself with no one watching: the avatar
  speaks, answers are typed in, the voice and video are measured."
- It runs on `run` and on `resume`. `--skip-selftest` exists for debugging only, and the page then says skipped.
- `sprintforge selftest [--json PATH] [--frames DIR] [--min-fps N] [--timeout S]` runs `controller/selftest.py` with the
  backend venv python (it needs aiortc). The script is a headless exam client against the kiosk listener
  `http://127.0.0.1:<kiosk port>`. It uses student routes only, sends `X-SprintForge: 1` on every POST, and labels the
  session "Setup self-test" with consent true.
- The client allows loopback ICE candidates in its own process, so the test also passes on a box with no network.
- It receives audio and measures it. It never plays it.
- **Pass bar.** Each item is a named check in the JSON:
  - live status ready within 120 s
  - the setup answers with an avatar
  - offer 200 and the first video frame within 30 s
  - exam start 200
  - the first question is spoken (`is_speaking` true, then false, within 90 s) with loud audio frames
  - two typed answers each get 200, and the avatar speaks again within 180 s each time. This was changed from
    90 s on 2026-10-15: a live (uncached) reply once took 91 s to synthesize under CPU load in the sandbox. A turn
    over 30 s is a **warning** in the JSON (`warnings`) and on the page, not a failure.
  - end 200
  - an average video rate of at least `--min-fps` (default 20; 720x960 expected on prof_duke), measured from the first
    frame to the end of the last spoken turn. A frame older than 3 s while the avatar speaks fails it as "the video
    froze" (2026-10-15 review fix). Only an HTTP 200 with a real boolean counts as an `is_speaking` reading; errors
    are retried and never count as "stopped speaking".
- **Exit codes:** 0 pass, 1 a check failed, 2 the test could not run.
- **JSON:** `schema:1`, `pass`, `checks` (each with `[{name, ok, detail, seconds}]`), `metrics` (`first_frame_s`,
  `fps`, `frames`, `size`, `audio_frames`, `loud_frames`, `turn_latency_s`), `frames` (the saved jpg names).
- **Frames:** up to 3 JPEGs of the avatar. They hold no student text, because the answers are fixed sample
  sentences in `selftest.py`.
- Setup saves the JSON and the frames into the run report (stick) as `selftest.json` and `selftest/*.jpg`.

**End states on the page and in the terminal**

| Outcome | Title | What it says |
|---|---|---|
| All passed | **Complete** | SprintForge is running. Setup opens the kiosk page in the box's browser (`sprintforge kiosk`), then shows the Open-exam and Show-professor-link buttons and how to Save to USB at the end. |
| Root steps missing | Waiting on the box owner | (exit 5) The text also says "SprintForge passed its self-test." when the self-test ran and passed (a missing step that does not block VERIFY, such as apt packages, still lets it run). |
| Cancel at the plan | **Stopped** | "Cancel was chosen at the plan. Nothing was changed." Exit 4; not a failure. |
| A second run while one is going | none: it never opens a window | The terminal says "SprintForge Setup is already running in another window." and exits 7. The first run is not touched. |
| Any failure, including the self-test | **Stopped: bring the stick back to Pat's laptop** | One line on what failed. Where the report is saved, as setup knows it: normally the stick (reports/<run>), or the box when the stick was read-only (then Save logs to USB copies it) The eject steps follow. |

- On a failure, a diagnostic bundle (10f) is written and `os.sync()` runs before the page shows the end state.
- Exit codes: 1 for a setup failure, **6 for a self-test failure** (new), 5 for pending, 4 for a Cancel at the plan,
  **7 for "already running"**.
- The launcher's closing line names each of these: 0 "SprintForge is installed, tested and running.", 4 "Setup was
  cancelled. Nothing was changed on this box." (no "bring it back" line: nothing failed), 5 "Waiting on the box owner
  (see the list above).", 7 "Setup is already running in another window.", anything else "Setup stopped (code N)..."
  with the bring-it-back line. Two codes name the next command (council 2026-10-19): 3 "A restart is needed (the
  window says why). Restart the box from the desktop power menu, log in as the team, and run:
  ~/sprintforge/tools/sfsetup resume", and 6 "The self-test failed, but SprintForge is installed. To run it anyway:
  sprintforge start --kiosk", then "Setup printed where the report is saved, just above." on a line of its
  own. The 6 line no longer sends the team back to the laptop; SprintForge is installed and can still be started.
- The self-test failure line "The self-test result and its frames are in the report" is printed only when
  `selftest.json` exists in the report (the test may not have been able to run at all).
- **One setup at a time.** `flow.run` takes the setup lock (flock in `$XDG_RUNTIME_DIR`, one per `SF_HOME`) before
  anything else: before `State`, the report, the stick sync and any window. A second "Launch this" or `setup.sh` while
  a run holds it prints the one line above and exits 7, touching nothing of the first run. A window left open by a run
  that already ended (for example after Cancel) does not hold the lock, so a new run is allowed.

**Honest progress (Pat, 2026-10-15): "display and be honest and show loading bars for as much as it can"**

The setup page is how Pat and the server administrator watch the install, so it shows what is happening while it happens, and
never more than is known.

1. **A bar for every step that takes longer than a few seconds.**
   - When the work can be counted, the bar is determinate:
     - bytes read and hashed from the stick
     - files unpacked
     - wheels installed: "Installing package 37 of 91: torch", counted from uv's output or the wheelhouse list
     - Ollama blobs placed
     - doctor checks done out of the total
     - self-test checks done out of the total
   - When it cannot be counted, the bar is indeterminate, an animated stripe that never fills. Next to it, the
     page names what it is waiting for and shows the elapsed seconds. Example: "Waiting for the avatar model to
     load (backend /health): 34 s so far."
2. **No made-up numbers.**
   - The overall percent comes from measured weights: bytes for copying, counts for the rest. The weights are
     fixed in code and stated in a comment.
   - A typical time is shown only when it was measured on this box in an earlier run (kept in `$SF_HOME/state`).
     It is labeled "last time: 1 min 9 s". It is never a guess.
3. **Every service has its own row while the services start:** Ollama, avatar backend, gateway, web edge. Each
   moves through starting, loading, ready (or failed), with elapsed time. Ready means its health check really
   answered.
4. **Stall honesty.**
   - When nothing has changed for 60 s, the "Now" line adds "No new output for 60 s, still working on <X>". It
     is calm and true, never an alarm.
   - When a step passes its hard timeout, it fails with what it was waiting for. That failure becomes the
     "bring the stick back" end state.
5. **"What it is doing right now":** a collapsible live log on the page with the last 30 terminal lines,
   scrubbed like the report. The professor can see the raw activity without a terminal.
6. **Self-test, live:**
   - each check gets a row as it runs
   - frames received and fps, updated every second while the avatar speaks
   - a small audio level meter (measured, never played)
7. **Done means the artifact exists.** A step turns green only after its result is checked: the file hash
   matched, the venv imports, the health check answered, the self-test JSON says pass. An exit code alone never
   turns it green.

**Save to USB (in the prototype)**
- The edge route is `POST /__sf/save-to-usb`. Its gating matches feedback: box-like profile, `SF_FEEDBACK` not `0`,
  `X-SprintForge: 1`.
- It runs one at a time: a second call while one runs gets a 409.
- It runs `$SF_HOME/bin/sfctl collect --reason save-to-usb` (timeout 180 s), then `os.sync()`.
- It returns `{"ok", "stick": true|false, "bundle", "feedback_copied", "message"}`.
- With no stick, it says that everything is safe on the box, and to plug the stick in and press again.
- The web UI puts a "Save to USB" button next to Feedback (box builds only). It confirms, shows progress, then
  shows the result with the eject steps: "In Files, click the eject arrow next to SPRINTFORGE. When it
  disappears, unplug the stick and bring it to Pat's laptop." The services keep running.
- Back on the laptop, `field_intake.py` (10f) reads it.

## 10h. The setup window: its own app window, not a browser tab (Pat, 2026-10-15)

Pat: the startup UI should "have its own display window like a real startup program or app", so it looks
trustworthy and professional to the professor. **Version for the first box test (Pat, 11:35 the same day): a GTK
window with the browser as the fallback. The Rust window is deferred to the next version**; its notes below stay
as the plan. The stick for the first test is due at 13:30 on 2026-10-15 (moved from 13:00 by Pat, who asked for a little
more polish).

**Events the flow emits for the view** (`events.emit(type, ...)`; `viewmodel.py` reduces them):
- `count`: `{step, label, done, total, current}`. Used for countable work: packages installed, Ollama blobs,
  doctor checks, self-test checks.
- `waiting`: `{step, text}`. Used for an indeterminate wait. The view computes elapsed time from the event time,
  and stall time from the last event of any kind.
- `service`: `{name, state, detail}`, with the four names and states from the schema.
- `selftest`: one line of `selftest.py --progress`, passed through unchanged.
- The existing `step`, `item_*`, `check`, `log`, `ask`, `answer`, `launch` and `final` events keep their meaning.
- The step `selftest` sits between `health` and `launch` in `STEP_IDS`.

**One source of truth.** The keyed local server (`sfsetup/uiserver.py`, section 3) stays. It gains
`GET /view?k=`, a fully reduced snapshot of everything the window shows, made in Python once
(`sfsetup/viewmodel.py`). The windows are thin renderers:
- They poll `/view` every 250 to 500 ms.
- They send `POST /answer {"approve": true|false}`, `POST /close`, and `GET /prof` (only when the professor-link
  button is clicked).
- Each one is a separate process, so a window crash never stops the install. The terminal stays the plain log,
  and an install keeps working without a window.

**The key reaches the window through its environment** (`SF_SETUP_UI_URL=http://127.0.0.1:<port>/?k=<key>`), never
on the command line. `/proc/<pid>/environ` is readable only by the same user.

**`/view` schema 1** (every field is present; null when it does not apply):
```
{ "schema": 1, "seq": <int, grows on every change>, "mode": "live"|"preview"|"replay",
  "box": "<host label>", "app_version": "<ver>", "started_utc": "...",
  "overall": {"percent": 0-100 | null, "basis": "<one line: what the percent measures>"},
  "now": {"text": "<what is happening>", "detail": "<counts, rate, time left>" | null,
          "bar": {"kind": "determinate"|"indeterminate"|"none", "value": 0.0-1.0 | null,
                  "label": "6.3 GB of 9.7 GB" | null, "elapsed_s": <int>, "last_time_s": <int> | null},
          "stalled_s": <int> | null},
  "steps": [{"id": "check|plan|copy|setup|owner|health|selftest|launch", "title": "...", "plain": "<one line>",
             "state": "waiting|working|done|attention|failed|skipped", "note": "..." | null, "elapsed_s": <int> | null}],
  "services": [{"name": "Ollama|Avatar backend|Gateway|Web edge", "state": "waiting|starting|loading|ready|failed|stopped",
                "detail": "..." | null, "elapsed_s": <int> | null}],
  "checks": [{"name": "...", "result": "PASS|FAIL|WARN|SKIP", "reason": "..."}],
  "selftest": {"done": n, "total": N, "fps": x | null, "frames": n, "audio_level": 0.0-1.0 | null,
               "checks": [{"name": "...", "state": "waiting|running|ok|fail|not-run", "detail": "..." | null}]} | null,
  "plan": {"items": [{"act": "ADD|KEEP|SKIP", "name": "...", "size": "1.6 GiB", "note": "..." | null}],
           "space": "<one line>", "root_steps": ["<one line each>"]} | null,
  "question": {"id": "plan", "text": "Install SprintForge as planned?", "answered": null|true|false,
               "auto_after_s": <int> | null} | null,
  "log": ["<last 30 scrubbed terminal lines>"],
  "final": {"state": "complete|pending|failed|selftest-failed|stopped|dry", "title": "...", "reason": "...",
            "report": "<where it was saved>" | null, "eject": "<eject steps>" | null, "exit_code": <int> | null} | null,
  "links": {"kiosk": "<url>", "student": "<url>", "prof_available": true|false} | null }
```
The HTML page keeps working, and `setup-page.html` replays (10f) are unchanged.

**Which window opens** (`uiserver` decides, then says which one in the terminal and the report):
1. **GTK.** The box's own `python3` imports `gi` with Gtk 4.0 (plus Adw 1 when present) or Gtk 3.0. The window is
   `sfsetup/uiwindow_gtk.py`, run as `python3 -m sfsetup.uiwindow_gtk` from the same package. It uses native
   widgets themed with GTK CSS in the JMU palette (dark purple, gold, the contrast rule), and has a header with
   the pixel Duke icon and "SprintForge Setup".
2. **Rust.** `setup/bin/sprintforge-window` on the stick: an x86_64 Linux eframe/egui binary built in WSL Ubuntu
   24.04, so it runs on any newer glibc. It needs only the desktop's own GL, X11 or Wayland and xkbcommon
   libraries, and embeds its fonts and the icon. It draws the same layout in the same palette. Its source is
   `deploy/ubuntu/window/` (Cargo), and the builder copies the release binary onto the stick.
3. **Browser.** The existing page through `open_browser`. The terminal says plainly that no app window could
   open and why.

`--ui-window gtk|rust|browser` forces one, for tests and screenshots. Without a desktop session, no window is
attempted. The run report records which one opened and why: `install.json` `window` is
`{"kind": "gtk"|"browser"|"none", "reason": "<the words the terminal printed>"}` (for "none" with no window wanted, the
reason starts "no setup window: ", for example "no desktop session" or "--no-ui"). `setup.sh`'s launcher greeting
names the SprintForge Setup window, and the browser only as the fallback.

**Window behavior**
- About 1000x720 and resizable, with a minimum of 720x560. A narrow window turns into one column.
- Nothing scrolls sideways.
- Keyboard: Tab order, Enter on the focused button, and Escape never cancels the install.
- Closing the window during an install asks "Setup keeps running in the terminal. Close this window?". The
  install is never stopped by closing the window.
- At the end, the Close button posts `/close`.
- The professor link is shown only after its button is clicked, with a Copy button. It is never logged.

**Dock and top-bar icon (GNOME on Wayland reads it from a .desktop file):**
- Setup writes `~/.local/share/applications/sprintforge-setup.desktop` (Name=SprintForge Setup, Icon=the PNG
  under `$SF_HOME/share/`, NoDisplay=true, StartupWMClass/app id `sprintforge-setup`).
- Both windows set that app id.
- It is the second stated write outside `$SF_HOME`. It is small, per user, and listed in the report.

**Screens to match** (the window shows one main area plus the steps column):
- plan: items, space, root steps, Install and Cancel
- copying: a determinate bar with bytes and rate
- setup: "Installing package n of N", determinate
- services: the four service rows, indeterminate while loading, with stall text
- health: the check rows
- self-test: live rows, fps, frames, and the audio meter
- end states: Complete, Waiting on the box owner, and Stopped (bring the stick back), as in 10g

### Air-gapped mode and station startup (2026-10-22)

`SF_AIRGAP=1` in `$SF_HOME/env` is explicit on-box only mode. Setup accepts `--airgap` and remembers it for
resume; `sprintforge airgap on|off` persists the choice and converges the station. Without a usable LAN address,
setup and Start select on-box mode automatically. `SF_AIRGAP_ACTIVE` records the effective mode separately so
an automatic fallback can recover when the network returns. Setup does not probe reachability or download in
this mode. It requires the complete verified local payload. All exam functions work on the box; room laptops
cannot connect. Rehearse a complete invented exam with Ethernet unplugged and Wi-Fi off on the real box.

In this mode the edge binds only the kiosk listener (`127.0.0.1:8699` on the box), no CA or leaf is prepared, no LAN links are printed, and ICE
offers loopback only. Box profiles always include loopback ICE even with a network. The Python runtime rejects
non-loopback DNS, connects and datagrams, including unexpected model-download fallbacks. Model hubs and telemetry
are disabled. The box Ollama unit disables cloud access; preload only loads an already-installed model.

Every Start entry point uses one station lock. Occupied ports must belong to this team's unit or supervisor
before any model is loaded. Readiness includes a loopback-only endpoint authenticated by the current internal
secret and identifying `SF_HOME`; another account's health page cannot satisfy it. Missing live credentials,
an address/mode change, or CA renewal coordinates a stop before new files are used and restarts our services.
A restart marker survives a failed stop. Automatic addressing follows the default route; `SF_LAN_PIN=1`
preserves an assigned address deliberately. The edge's served leaf is compared with the installed leaf.

TLS failure leaves loopback working and produces a LAN warning. This supersedes the older all-listeners gate.
The Student and Professor entries open the native app window on loopback. Chromium app mode is preferred,
then system WebKitGTK with working WebRTC plugins, then a private kiosk browser. Repeated launches reuse one
window. Closing the window leaves services running; `sprintforge stop` releases them. Professor access still
requires its cookie: the app uses the private team token handoff, with no credential in process arguments.

Before Begin, preview revision, connected avatar and current setup must agree. No exam is created until media
is received and playback succeeds. Sustained connection loss pauses answers and allows reconnecting to the
same saved session and repeating its current question. The exam's wall-clock deadline continues. Microphone
capture stops on release, End, blur, or navigation, including when a permission prompt completes late.
Disk admission and substantial writes check shared filesystem space and remaining user quota.

Failure evidence includes bounded last-80-line stdout/stderr tails, journals since boot, current network and
TLS metadata, status/doctor, GPU, disk/quota, login session, browser output, controller hashes and venv package
versions. It excludes keys, credentials, browser profiles and exam records. Bundles have a 16 MiB cap and list
trimmed or unavailable parts. Start, doctor and app failures retain a local bundle without automatic USB writes.
Feedback includes its recent client errors and failed request method/path/status, never request bodies or query
values. Save to USB and the field intake preserve and present the added `runtime.txt` and app-window logs.

## 11. Things nobody does

- No agent commits, pushes, deploys or sends anything. Pat or Joseph do.
- Nothing writes outside `$SF_HOME` on the box except the listed root steps and this list (corrected 2026-10-19; the
  earlier wording named only the root steps, which was not the whole truth):
  - the user units `sf-ollama`, `sf-backend`, `sf-gateway`, `sf-edge`, `sf-tts`, `sf-diag@` (`.service`) and
    `sprintforge.target` in `~/.config/systemd/user`
  - the launcher-icon file `~/.local/share/applications/sprintforge-setup.desktop` (written by setup)
    - the app-grid entry `~/.local/share/applications/sprintforge.desktop`, its Professor action, and the Student
      and Professor desktop/application shortcuts. The icon is copied to `$SF_HOME/share/sprintforge.png`.
    - `~/.local/bin/sprintforge`, a wrapper over the existing `bin/sfctl`, and a marked PATH block appended once
      to `~/.bashrc` so new Bash terminals work before another login. Existing terminals may export that PATH.
  - GNOME's gvfs metadata (`~/.local/share/gvfs-metadata`), where `gio set metadata::custom-icon` records the Duke Dog
    icon for "Launch this" on the stick
  - `$XDG_RUNTIME_DIR/sprintforge` (the professor token, the internal secret, the supervisor pid; gone at logout) and
    the setup lock `$XDG_RUNTIME_DIR/sprintforge-setup-<tag>.lock`
  - a small `/tmp/sfsetup-window-*` folder per setup run (a ready marker and the window's stderr; nothing removes it
    but the box's own /tmp cleanup) and a one-line marker the launcher makes with `mktemp` and removes when its window
    closes
  - the user journal, where the services log (`sprintforge logs <unit>`)
  - the linger flag (`loginctl enable-linger`), only when opted in with `--with-optional-root-steps`
  - the stick itself (`reports/`, `reports/diag`, `reports/feedback`), which is not the box
  Everything else, the kiosk browser profile and Ollama's home included, lives under `$SF_HOME`.
- No secret, token, or student text goes into a log, a report, or the stick. (One stated exception since 2026-10-15: tester feedback screenshots, section 10f.)

### Deferred (2026-10-19 council)

Found by the first-install council and not fixed before the 11:30 install. Each is a known gap, not a surprise.

- **Ollama has no gate against other local users.** Our Ollama listens on `127.0.0.1:11535` and answers anyone on the
  box who can reach loopback. Closing it needs an owner-match firewall rule from IT (a rule that lets only the team's
  own user reach that port), or a small gating proxy in front of it that checks a secret.
- **LAN clients can trigger feedback writes and Save to USB.** The edge answers `POST /__sf/feedback` and
  `POST /__sf/save-to-usb` on every listener while `SF_FEEDBACK` is not `0` (10f, 10g), so a laptop on the LAN can
  add feedback files to the team's disk or start a save. Fix: cap the feedback bytes accepted per hour, and require the
  professor cookie for both routes off the kiosk listener.
- **No `sfctl uninstall` command yet.** Removal is a hand-typed list (START-HERE.txt, "UNDO OR REMOVE"). `sprintforge stop`
  is the undo; `sfctl rollback` only helps after an update.
- **The consent text lacks the storage location and the retention period.** This is a client requirement, and Sam owns
  the wording. Until it says where recordings and feedback are kept and for how long, do not call the consent text
  final.
- **`sprintforge start` does not run `systemctl --user reset-failed`.** With the `StartLimit` lines above, five starts in ten
  minutes (setup's own included) leave a unit failed until someone runs it by hand. Add it to `sprintforge start`
  (`controller/sfctl.py`, not part of this change).
