# Give this to an AI assistant: run SprintForge Lite on a teammate's Windows PC

Historical Windows CPU/Lite setup from Sprint 2. For the current portfolio demo, see the [README quickstart](../README.md#quickstart).

```text
This record describes Rory's Sprint 2 Windows CPU profile. It assumes a local copy of the historical Lite source.

First, inspect this computer and tell me what is already installed. Check Git, uv, Node.js/npm, and Ollama. The project setup uses uv to obtain Python 3.12. If a prerequisite is missing, install it using its official installer, then verify its command works in a new PowerShell session. Do not ask me to download Wav2Lip weights, a sample talking-head avatar, or NVIDIA/CUDA packages for Lite.

Keep any existing SprintForge installation and its data intact. Choose a short local checkout path outside OneDrive, such as %USERPROFILE%\SprintForge-Lite. If that folder already exists, inspect its Git status before changing it; do not overwrite or reset uncommitted work.

In the historical Lite checkout, read README.md plus setup-cpu.ps1. Make sure Ollama is installed and running. Then run the one-time Lite setup from the repository root:

    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup-cpu.ps1

This setup creates gateway-venv, installs Python and web dependencies, downloads the Piper en_US-lessac-medium voice and faster-whisper base.en model, and pulls llama3.2 through Ollama. These model files are intentionally absent from Git. Report any failed download or install command; do not silently replace the configured model.

Before launching, check whether ports 38100 and 38111 are already in use. If another SprintForge copy is running, identify its checkout and use that copy's Stop-SprintForge.ps1; do not kill unrelated processes or delete its data. Start Lite from the new checkout:

    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-SprintForge.ps1 -Lite

Confirm the launcher says "Mode: lite" and that these pages load:

    http://127.0.0.1:38111/#/professor
    http://127.0.0.1:38111/#/student

Run a brief local test with invented student details, including a nine-digit invented JAC number. Check that question speech plays, the browser requests microphone access when answering, an answer is transcribed, and the professor can open the resulting session and play its recording. Report what was actually tested and any failures. Do not use real student data for this setup test.

To stop the copy you started, run from its repository root:

    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Stop-SprintForge.ps1 -SkipFinalize

If setup or launch fails, preserve the checkout and check the command output and session logs. Do not reset, delete, commit, or push changes unless I ask. Tell me the exact failing step, error, and next action.
```

Official prerequisite downloads: [Git](https://git-scm.com/download/win), [uv](https://docs.astral.sh/uv/getting-started/installation/), [Node.js](https://nodejs.org/en/download), and [Ollama](https://ollama.com/download/windows).

Lite does not require the original Wav2Lip weights or NVIDIA GPU. It uses a Piper voice, faster-whisper speech recognition, and Llama 3.2. The CPU profile omitted the separate professor-avatar experiments.
