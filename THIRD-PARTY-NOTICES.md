# Third-party notices

This package contains our own code (`controller/`, `config/`, the scripts in the top folder, and
`upstream/web/src/sprintforge/`) plus a modified copy of other people's open-source code. Model
weights are not included. Each person downloads them and accepts their licenses.

## Shipped in this package

| Part | Where | License | Notes |
|---|---|---|---|
| Linly-Talker-Stream | `upstream/` | Apache 2.0 | `upstream/LICENSE` and `upstream/NOTICE`. Cloned from https://github.com/Kedreamix/Linly-Talker-Stream at commit `376710813868f05e679a01bde93c7162961e567c`, then modified (list in `docs/team/LEGACY-WINDOWS-RUNTIME.md`, section "What we changed in the upstream code"). |
| Wav2Lip model code (Python only) | `upstream/src/avatars/wav2lip/models/` | Apache 2.0 as published by LiveTalking | Copied unchanged from https://github.com/lipku/LiveTalking at commit `b3e7490a20e7a6330492f8a6ea8200a5d50279d1`. License in `third_party/LiveTalking/LICENSE`. The network design comes from the Wav2Lip research project, whose own repository limits use to personal, research and non-commercial purposes. Treat this prototype as non-commercial. |
| Third-party code inside upstream | `upstream/src/avatars/...` | Various (see each folder) | Came with the upstream clone. Two of the engines are used here: Wav2Lip and MuseTalk. The Professor Duke avatar's backend id is `prof_duke_mt` in `config/avatars.json`, and the class server ran it on MuseTalk when Pat checked release 2026.11.10-3 in the room on 2026-11-10. (Corrected 2026-11-11: this line used to say only Wav2Lip is used.) |
| MuseTalk model code (`unet.py`, `vae.py`) | `upstream/src/avatars/musetalk/models/` | The `LICENSE` file in that folder states "MIT License", "Copyright (c) 2024 Tencent Music Entertainment Group" | Taken from https://github.com/TMElyralab/MuseTalk at commit `0a89dec45a0192b824e3cf4daf96c239440c5ed8` (entry "musetalk-model-code" in `deploy/ubuntu/download_manifest.json`). The same LICENSE file lists what MuseTalk builds on: sd-vae-ft-mse, whisper and face-parsing.PyTorch under the MIT license, and DWpose under Apache-2.0. |
| Web libraries | installed by `npm ci` | Vue MIT, Vite MIT, Bootstrap MIT, Bootstrap Icons MIT, marked MIT, highlight.js BSD 3-Clause | Not shipped; downloaded at setup. |
| Python libraries | installed by `uv` | PyTorch BSD-style, aiortc BSD, faster-whisper MIT, kokoro-onnx MIT, onnxruntime MIT, pypdf BSD 3-Clause, Pillow MIT-CMU | Not shipped; downloaded at setup. Check each project for the exact terms. |

## Downloaded by each person (never shipped)

The optional CPU profile installs `piper-tts` 1.8.0 from
https://github.com/OHF-Voice/piper1-gpl (GPL-3.0) and downloads the `en_US-lessac-medium`
voice from https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/lessac/medium.
The voice's model card links the Lessac dataset license; consult that card rather than
assuming all voices have the same terms. Model weights are excluded from Git.

| Model or tool | Source | License |
|---|---|---|
| Wav2Lip weights `wav2lip256.pth` and the sample avatar `wav2lip256_avatar1` | LiveTalking's model folder (links in README) | Wav2Lip: personal, research and academic use only, no commercial use. The sample avatar's terms are not stated; use it for testing only. |
| MuseTalk 1.5 weights (unet.pth and musetalk.json in the musetalkV15 folder) | Hugging Face repository TMElyralab/MuseTalk | `deploy/ubuntu/download_manifest.json` records "MIT (code); model card allows academic and commercial use" for the weights and "MIT" for the config. The model card itself was not read for this note: it needs a human read before any use outside this class. |
| Stable Diffusion VAE ft-MSE and Whisper tiny, used by MuseTalk | Listed in `deploy/ubuntu/download_manifest.json` (entries "sd-vae-ft-mse" and "whisper-tiny") | The manifest records "MIT" for the VAE and "Apache-2.0" for whisper-tiny. |
| Kokoro-82M voice (`kokoro-v1.0.int8.onnx`, `voices-v1.0.bin`) | https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0 | Kokoro-82M weights: Apache 2.0 |
| faster-whisper `base.en` | Hugging Face `Systran/faster-whisper-base.en` | faster-whisper: MIT. Whisper weights (OpenAI): MIT |
| Whisper `base` for the backend fallback (optional) | Hugging Face `openai/whisper-base` | MIT |
| S3FD face detector | https://www.adrianbulat.com/downloads/python-fan/s3fd-619a316812.pth (face-alignment project) | face-alignment code: BSD 3-Clause. Check the project for the weights' terms. |
| Llama 3.2 (3B) | `ollama pull llama3.2` | Llama 3.2 Community License (Meta) |
| nomic-embed-text (optional) | `ollama pull nomic-embed-text` | Apache 2.0 |
| Ollama | https://ollama.com | MIT |

## Our images

`config/avatars/duke-dog.jpg` is a generated image with no official logo. The pixel and puppet
versions are drawn from it or from templates by the scripts in `controller/`. `config/avatars/prof_duke.jpg`
is an AI-generated synthetic portrait for the fictional Professor Duke persona. `shadow.svg` is a plain
silhouette. No photos of real people are included.
