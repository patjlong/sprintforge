> Historical contributor audit from the Sprint 2 CPU profile. Hardware and timings describe Rory's October 13 computer. They are not measurements of this tree or the Ubuntu box. The later consent and recording work is now integrated. The Windows CPU profile is separate from the box governor and wheel payload.

# Sprint 2 CPU laptop audit

Measured October 13, 2026, on this user's computer. The work was confined to the historical Sprint 2 CPU profile checkout.

## Hardware and confirmed problems

- Intel Core i7-1360P, 12 cores / 16 logical processors.
- Approximately 31.6 GiB physical memory (32 GB installed).
- Intel Iris Xe graphics; no NVIDIA/CUDA GPU detected. The installed backend reports `torch.cuda.is_available() == False`.
- The original student audio path requires WebRTC and a Wav2Lip backend even for simple avatars. This is a poor fit for this computer. Lightweight rendering alone would not have removed that dependency.
- Audio submission in the newly installed development environment failed with `open() got an unexpected keyword argument 'metadata_errors'`: faster-whisper 1.2.1 calls an API removed in the newly resolved PyAV 19.0.1. Pinning PyAV 16.0.1 repaired the development voice test. The original installation also has PyAV 19, but its answer-submission failure was not independently reproduced in this audit.
- Kokoro speech generation was slow under the current running-app workload. A lighter CPU voice performed substantially better on the tested text.

## Changes made

| Component | CPU profile decision | Reason |
|---|---|---|
| Avatar video / Wav2Lip | Bypass the backend; render simple avatars in the browser or show a photo still | Avoid CUDA-oriented rendering and the hidden backend dependency for audio |
| Audio transport | Play local WAV speech directly in the student browser | No WebRTC, backend polling, or 45-second speech-start timeout in this mode |
| Voice | Use Piper `en_US-lessac-medium` | Tested faster on the actual computer; keeps speech local |
| Listening | Keep faster-whisper `base.en`, CPU int8; use beam size 1 in the CPU profile | Existing small model fits this machine; fewer decoding candidates reduced delay on the synthetic sample |
| Audio decoding | Pin PyAV 16.0.1 | Restores the decoder API required by the pinned faster-whisper version |
| Decision model | Retain Llama 3.2 3B | Faster Qwen candidate confidently missed the partial-answer case |
| Model selection | Read `conversation.model` from config | Allows controlled future comparisons instead of a hardcoded model |
| Pixel avatar move selection | Disable model-selected moves in the CPU profile | Remove an extra presentation-only model call; state animation remains |

The CPU profile uses one installed Piper voice. Avatar-specific Kokoro voices map to `en_lessac`; photo avatars do not lip-sync. The full GPU profile remains available by starting without `-Lite`.

## Measurements

### Speech generation and transcription

The sample was 33 words of invented database explanation. These are small development measurements, not general performance claims. The original app remained running, and some earlier benchmark activity overlapped, so the timings describe this workload rather than a controlled idle-machine comparison. Generated voices also differed in speaking duration.

| Test | Measured times |
|---|---|
| Kokoro, 4 CPU threads, two warm samples | 19.823 s and 37.624 s to generate 14.144 s of audio |
| Piper Lessac, two samples | 0.990 s and 0.689 s to generate about 11 s of audio |
| Whisper base.en, beam 5, two runs on the Kokoro sample | 3.870 s and 3.632 s |
| Whisper base.en, beam 1, two runs on the same sample | 3.106 s and 3.183 s |

Both Whisper settings returned the complete expected synthetic transcript. This does not establish equivalent accuracy for real students, technical vocabulary, accents, or classroom noise. Beam 5 remains available in the full profile.

### Language-model comparison

Installed Qwen2.5 1.5B for comparison; it is not enabled by default. Both models were tested using the existing letter/logprob router, its examples and a calibration prior, with a 2,048-token context. Six invented answers and two generated follow-ups per model were evaluated. The test bypasses the application's quick control rules to inspect model behavior directly.

| Model | Median router call | Two follow-up calls | Important quality result |
|---|---|---|---|
| Llama 3.2 3B | 2.47 s | 3.078 s, 1.329 s | Abstained on the thin answer; the application can use its safe partial-answer fallback |
| Qwen2.5 1.5B | 1.18 s | 1.438 s, 0.646 s | Confidently classified “They are both keys in a database” as complete rather than partial |

Llama also misclassified the raw stop example in this model-only test; the actual application's quick stop rule covers that phrase. Neither six-case test is sufficient to approve a model for attainment suggestions or grading. A larger representative evaluation is needed before replacing the router.

## Verification

- Frontend production build passed using `CONFIG_FILE=config_poc.yaml`.
- Four playback tests passed: completion, interrupt during synthesis, interrupt during playback, and blocked playback cleanup.
- Python syntax, PowerShell syntax, and Git whitespace checks passed.
- A separate gateway on port 38200 completed a two-question exam using Piper-generated answer audio. Both answers were transcribed and saved; the session completed without a talking-head backend connection.
- In that API smoke test, question speech took 1.490 s and 0.569 s; answer submission took 1.238 s and 1.415 s. The answers requested skipping, so those timings do not measure generated follow-up latency.
- Real microphone capture and actual browser playback have not been verified with this new profile. Classroom noise, repeated full exams, and follow-up quality remain hands-on checks.

Reproducible tools: `controller/benchmark_cpu_models.py`, `controller/benchmark_cpu_speech.py`, and `controller/smoke_cpu_exam.py`. Raw local results are in ignored `runtime/` JSON files. Do not treat these synthetic runs as real student evidence.

## Run the CPU profile

The development Python environment, frontend dependencies, and Piper voice were installed during this audit. The Whisper cache and existing Llama model are available on this computer. On another computer, run `setup-cpu.ps1` first.

Stop the installed copy before starting the development copy on the same ports:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "C:\SprintForge\Stop-SprintForge.ps1"
```

Then, from this development checkout:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-SprintForge.ps1 -Lite
```

The normal `Stop-SprintForge.ps1` in this checkout stops this checkout's services. Neither launcher updates or replaces the other checkout.

## Remaining Sprint 2 goal work

This audit addresses local performance and voice reliability. Two-step consent, retaining recorded answer audio for professor playback, displaying suggested attainment, and testing on the intended second machine still need implementation or verification. The current app continues to save answers as text and discard student audio.

## Primary references

- Piper engine and Python API: https://github.com/OHF-Voice/piper1-gpl and https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/API_PYTHON.md
- Piper Lessac voice and model card: https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/lessac/medium
- faster-whisper CPU int8 support and decoding parameters: https://github.com/SYSTRAN/faster-whisper
- Qwen2.5 1.5B distribution: https://ollama.com/library/qwen2.5:1.5b

Piper engine licensing and voice-specific terms are recorded in `THIRD-PARTY-NOTICES.md`; weights and runtime data are excluded from Git.
