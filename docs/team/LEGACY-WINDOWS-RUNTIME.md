> Historical runtime guide retained from the repository's earlier README. The original machine tests and dates below do not certify a new computer. For current contributor setup, feedback, and USB updates, use [START-HERE.md](../../START-HERE.md). This full GPU runtime is optional and separate from the teammate helper. Commands below run from the repository root. Recheck paths and prerequisites before using them.
# SprintForge prototype

SprintForge is a talking avatar that runs practice interviews and oral exams. A professor sets up a
question bank. A student opens a page, the avatar asks the questions out loud, and the student
answers by voice. The avatar decides when to ask a follow-up. It never grades. Everything runs on
your own computer: speech recognition, the voice, the language model and the lip-sync.

This folder is a copy of Pat's working prototype (29 September 2026), cleaned up so you can run it
on your own machine. It has no model weights, no personal data and no photos of real people.

## What is inside

| Folder or file | What it is |
|---|---|
| `controller/` | Our Python gateway (`gateway.py`, port 38100): interview engine, avatar catalog, local voice (Kokoro) and local speech recognition (faster-whisper), the decision model, question drafting from course materials, and the avatar builders. |
| `upstream/` | A modified copy of Linly-Talker-Stream: the lip-sync backend (Wav2Lip over WebRTC, port 38110) and the Vue web page (port 38111). Our pages are in `upstream/web/src/sprintforge/`. |
| `config/` | Sample courses and question banks, the avatar presets, and `sources.json` (all settings). |
| `models/` | Empty. Setup downloads the Kokoro voice here. |
| `notes/` | Optional text notes for the brainstorm console. |
| `third_party/` | License of the LiveTalking code we reuse. |
| `setup-windows.ps1`, `setup-linux.sh` | One-time setup. |
| `Start-SprintForge.ps1`, `Stop-SprintForge.ps1` | Start and stop on Windows. |
| `start-linux.sh`, `stop-linux.sh` | Start and stop on Linux (untested). |
| `doctor.py`, `doctor.ps1` | Checks your machine and prints what is missing. |

The pages:

- `http://127.0.0.1:38111/#/student`: the exam or interview, as a student sees it.
- `http://127.0.0.1:38111/#/professor`: setup, question banks, avatars, live monitor, session review.
- `http://127.0.0.1:38111/#/brainstorm`: the original upstream chat console. Not part of SprintForge.

## Hardware

| Feature | What it needs |
|---|---|
| Lip-sync avatar (a face that talks) | An NVIDIA GPU with a current driver. Tested on an RTX 3070 Laptop GPU with 8 GB. |
| The avatar's voice in the student view | The same GPU backend, for every avatar type. See the note below. |
| Pixel and puppet avatars (Duke Dog) | Drawn in the browser. No GPU for the drawing itself. |
| Voice (Kokoro) and speech recognition (faster-whisper) | CPU only, inside the gateway. |
| Language model (llama3.2 3B in Ollama) | Runs on the GPU if Ollama finds one, otherwise on the CPU (slower). |
| Voice preview in the professor view | CPU only (the gateway plays it directly). |

**Known limit: the voice goes through the GPU backend, even for still avatars.** In the student view
the page always opens a WebRTC link to the lip-sync backend. For pixel, puppet and silhouette
avatars it still renders the default Wav2Lip avatar out of sight and plays only its audio track. So
without the backend (and its Wav2Lip weights and default avatar) the student view has no voice. The
professor view works without it. The backend's code falls back to the CPU when torch finds no CUDA
GPU, but nobody has tested that, and it is likely too slow for live use.

Tested machine: Windows 11, AMD Ryzen 9 5900HS, 16 GB RAM, RTX 3070 Laptop GPU 8 GB, NVIDIA
driver 591.44. Run it plugged in. On battery the laptop GPU throttles and everything stalls.

Disk: plan on about 10 GB. The backend environment with torch is about 5 GB, llama3.2 is 2 GB,
the Wav2Lip weights are 215 MB and the sample avatar is 350 MB.

## Install on Windows (tested)

1. Install these first, then open a new PowerShell window:
   - uv: https://docs.astral.sh/uv/getting-started/installation/ (it installs Python for you)
   - Node.js 20 LTS or newer: https://nodejs.org/
   - Ollama: https://ollama.com/download
   - A current NVIDIA driver (check with `nvidia-smi`).
2. Download the two Wav2Lip files yourself (see [Models](#models)).
3. Unzip this folder to a short path without OneDrive sync, for example `C:\SprintForge`. Some
   upstream files sit about 140 characters deep, and Windows stops at 260 characters by default.
   Then run:

   ```powershell
   cd C:\SprintForge
   Set-ExecutionPolicy -Scope Process Bypass
   .\setup-windows.ps1 -Wav2LipWeights "$HOME\Downloads\wav2lip256.pth" -SampleAvatar "$HOME\Downloads\wav2lip256_avatar1.tar.gz"
   ```

   It takes a while: torch alone is a few GB. At the end it runs the doctor.
4. Options: `-SkipNpm`, `-SkipModels`, `-WithRetrieval` (also pulls `nomic-embed-text`),
   `-WithWhisperFallback` (backup speech recognition for the backend).

## Install on Linux (untested)

`setup-linux.sh` is written for Ubuntu 22.04 with an NVIDIA driver. Nobody has run it yet.

```bash
sudo apt install curl ffmpeg libsndfile1 libgl1 libglib2.0-0
# install uv, Node.js 20+, Ollama and the NVIDIA driver first
bash setup-linux.sh --wav2lip ~/Downloads/wav2lip256.pth --sample-avatar ~/Downloads/wav2lip256_avatar1.tar.gz
bash start-linux.sh
bash stop-linux.sh
```

If you get it working, write down what you changed so we can fix the script.

## Models

Setup downloads these when you run it. Nothing is downloaded before that.

| Model | Where it comes from | Where it ends up |
|---|---|---|
| Kokoro-82M int8 voice | https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0 (`kokoro-v1.0.int8.onnx`, `voices-v1.0.bin`) | `models/kokoro/` |
| faster-whisper `base.en` | Hugging Face, `Systran/faster-whisper-base.en` | your Hugging Face cache (`~/.cache/huggingface`) |
| S3FD face detector (only for building lip-sync avatars) | https://www.adrianbulat.com/downloads/python-fan/s3fd-619a316812.pth | your torch cache (`~/.cache/torch/hub/checkpoints`) |
| llama3.2 | `ollama pull llama3.2` | Ollama's model folder |
| Whisper `base` (optional backend fallback) | Hugging Face, `openai/whisper-base` | your Hugging Face cache |

**Wav2Lip is a manual download.** Its license allows personal, research and academic use only, so
we do not pass the weights around. Each of us downloads them from LiveTalking's model folder:

- Google Drive: https://drive.google.com/drive/folders/1FOC_MD6wdogyyX_7V1d4NDIO7P9NlSAJ?usp=sharing
- Quark (mirror): https://pan.quark.cn/s/83a750323ef0

Get two files from there:

- `wav2lip256.pth` (215 MB). Setup copies it to `upstream/models/wav2lip.pth`.
- `wav2lip256_avatar1.tar.gz` (353 MB). Setup unpacks it to `upstream/data/avatars/wav2lip256_avatar1/`.
  This is LiveTalking's sample face. It is the default avatar in `upstream/config/config_poc.yaml`,
  and it is what carries the voice for the pixel and puppet avatars.

Setup prints a warning if a file's SHA256 does not match the one we tested:

```
wav2lip256.pth             b22d7ac86295df667644b17254dc71250c2600b89e20403e90e58812450bc173
wav2lip256_avatar1.tar.gz  8e8c82bf973b91db799ed8b557d1b869438e094bcd1b0cf0bd72b208d5329369
kokoro-v1.0.int8.onnx      6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb
voices-v1.0.bin            bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d
```

Already downloaded them later? Run `.\setup-windows.ps1 -SkipNpm -SkipModels -Wav2LipWeights <path> -SampleAvatar <path>`.

## Run

```powershell
.\doctor.ps1              # what is missing (read only)
.\Start-SprintForge.ps1   # starts everything and opens the student page
.\Stop-SprintForge.ps1    # stops only what Start started
```

- Start checks that ports 38100, 38110 and 38111 are free. It never stops anything it did not start.
- If the Wav2Lip weights or the default avatar are missing, Start still runs the gateway and the
  web page, prints a warning, and opens the professor view.
- The first start of the backend can take a few minutes (torch and the avatar frames load).
- Session logs go to `sessions/<date-time>/`. Interview records go to `runtime/interview-sessions/`.
  Set `SPRINTFORGE_SESSIONS` to put the logs somewhere else.
- `Stop-SprintForge.ps1 -SkipFinalize` skips the brainstorm summary step and stops faster.

A first try: open the professor view, pick the sample course "SAMPLE 454", the "Duke Dog"
avatar and the sample oral exam, then open the student view and press Begin.

## Your own lip-sync avatar

In the professor view, Avatars tab, add a photo of a person (with their permission) and choose
lip-sync. That runs `controller/make_idle_avatar.py` and writes `upstream/data/avatars/custom-<id>/`.
To make it the default instead of the sample face, set `model.avatar_id` in
`upstream/config/config_poc.yaml` to that folder name. Built avatars contain real face frames:
they stay in `runtime/` and `upstream/data/`, which git ignores. Never commit them.

## Optional: a second computer as an assist host

The short model calls (the one-token follow-up decision, follow-up questions) can run on a second
computer, so they do not compete with lip-sync for your GPU. Your own Ollama is always the fallback,
so an exam never depends on the network. The two machines must reach each other, for example on the
same network or VPN.

On the second computer:

1. Install uv, Ollama and this folder. Run `ollama pull llama3.2`.
2. Create a Python and start the agent. It listens on all addresses, so it requires a token, and it
   creates one on first start if the file does not exist:

   ```bash
   uv venv --python 3.12 assist-venv
   uv pip install --python assist-venv/bin/python numpy
   assist-venv/bin/python controller/retrieval_agent.py --config config/retrieval-assist.json \
       --state-dir runtime/assist --host 0.0.0.0 --port 38120 --token-file ~/.sprintforge/assist-token
   ```

   (On Windows use `assist-venv\Scripts\python.exe`. numpy is optional but faster.)
3. Allow port 38120 through that computer's firewall, only from your network.

On the computer that runs the avatar:

1. Copy the token file from the second computer to, for example, `~/.sprintforge/assist-host-token`.
   Keep it private and keep it outside this folder (git here ignores `assist-token*` and `*.token`
   files, but outside is safer).
2. Add the host to `config/sources.json` (the list is empty by default):

   ```json
   "assist": {
     "hosts": [
       {
         "name": "assist-1",
         "url": "http://192.0.2.10:38120",
         "token_file": "~/.sprintforge/assist-host-token",
         "timeout": 8
       }
     ]
   }
   ```

   Replace `192.0.2.10` with the second computer's address.
3. Run `.\doctor.ps1`. It should say the assist host answers `/health`. Then restart SprintForge.
4. `controller/bench_hosts.py` compares the speed of your machine and the assist hosts.

A host whose token file is missing is skipped quietly. A host that fails is skipped for a minute.

## Settings worth knowing (`config/sources.json`)

- `tts.voice`: the default Kokoro voice. Each avatar sets its own voice too.
- `asr`: faster-whisper model and device (CPU, int8 by default).
- `router.abstain_below`: how sure the decision model must be before it acts.
- `retrieval.enabled`: off by default. Turn it on to let the brainstorm console search `notes/`
  with embeddings (needs `ollama pull nomic-embed-text`).
- `web.enabled`: off by default. When on, the brainstorm console may send search questions to DuckDuckGo.
- `export_root`: empty by default. If you set a folder, the brainstorm console copies a cleaned
  session summary there when you stop.
- `mac`: an optional read-only remote status query for the brainstorm console. Off and empty by default.

## Sample data

- `config/courses.json` has two sample courses: "SAMPLE 454" (systems analysis and design) and
  "SAMPLE 101" (career readiness). Both are marked as samples.
- `config/question-banks/sample-oral-exam.json` and `sample-interview.json` are invented stand-in
  questions for demos. Replace them with a professor's own bank.
- No student sessions, recordings or course materials are included.

## Known gaps

- The voice needs the GPU backend for every avatar type (see Hardware).
- Only Windows is tested. The Linux scripts are untested.
- The CPU fallback of the backend is untested.
- Use Chrome or Edge. The student page needs microphone permission.
- One student session at a time (`max_session: 1` in `config_poc.yaml`).
- The brainstorm console (`#/brainstorm`) still carries an old project name in its title and header.
- Some code comments mention the original setup (a laptop plus a second computer). They do not change behavior.
- The avatar builders were tuned on a small set of photos. Expect to adjust settings.

## Tests

```powershell
upstream\.venv\Scripts\python.exe -m unittest controller.test_materials_md
upstream\.venv\Scripts\python.exe controller\test_pixel_feedback.py
```

## What we changed in the upstream code

Base: https://github.com/Kedreamix/Linly-Talker-Stream at commit
`376710813868f05e679a01bde93c7162961e567c` (Apache 2.0).

Changed files:

- `src/asr/engines/__init__.py`, `src/asr/factory.py`: add the `gateway` speech engine.
- `src/asr/engines/whisper.py`: local Whisper fallback decoded in memory.
- `src/server/routes/audio.py`: stop the avatar from saying each reply twice.
- `src/server/routes/webrtc.py`: each connection can name its avatar; no outside STUN server
  (set `POC_STUN` to opt back in).
- `src/tts/engines/__init__.py`, `src/tts/factory.py`: add the `gateway` voice engine.
- `web/index.html`, `web/src/main.js`: the page title, no CDN links, and routing between the
  SprintForge pages and the brainstorm console.
- `web/src/App.vue`, `web/src/composables/useI18n.js`, `web/src/locales/en-US.js`: the brainstorm
  console, English only, hold-to-talk sends audio to the local `/asr` route.
- `web/vite.config.js`: the `/gw` proxy to our gateway on 38100.
- `.gitignore`: keeps `uv.lock` and the Wav2Lip model code, and only ignores the top-level
  `models/`, `data/` and `logs/` folders.

Added files:

- `config/config_poc.yaml`: ports 38110 and 38111, gateway voice and speech, default avatar.
- `src/asr/engines/gateway.py`, `src/tts/engines/gateway.py`: forward speech and voice to our gateway.
- `src/avatars/wav2lip/models/*.py`: Wav2Lip network code copied from LiveTalking (upstream expects
  you to supply it).
- `web/src/sprintforge/`: the SprintForge student and professor pages.
- `web/public/avatars/duke-dog-puppet/`: the Duke Dog puppet rig.
- `uv.lock`: the exact Python versions we ran.

## Licenses

Short version. Details are in `THIRD-PARTY-NOTICES.md`.

- Linly-Talker-Stream: Apache 2.0 (`upstream/LICENSE`, `upstream/NOTICE`).
- LiveTalking (the Wav2Lip network code): Apache 2.0 (`third_party/LiveTalking/LICENSE`).
- Wav2Lip weights: research, academic and personal use only. That is why each person downloads them.
- Kokoro-82M: Apache 2.0.
- faster-whisper: MIT.
- Llama 3.2: Llama 3.2 Community License.
- Ollama: MIT.

Because of Wav2Lip, treat the whole prototype as non-commercial.

## Left out of this copy to keep it small (2026-09-29)

- `upstream/src/avatars/talkinggaussian/`: an engine we do not use. It needs a training video per person, and its bundled renderer is licensed for research and evaluation only. Get it from the Linly-Talker-Stream repository if you ever want it; the backend only loads it when `model.type` is `talkinggaussian`.
- Upstream's README screenshots (`upstream/assets/linly_web*.png`, `HOI*.png`), so those images show as missing in upstream's own README.
- `duke-dog-puppet/check.png`, a preview the builder writes; `controller/make_puppet_avatar.py` recreates it.
