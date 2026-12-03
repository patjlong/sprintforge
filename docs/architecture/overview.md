# Architecture overview

How one exam request travels through SprintForge. Ports are not shown here; their single home is
[CONTRACT.md](../../deploy/ubuntu/CONTRACT.md) section 3. Edge routing rules are in section 9.

For the full picture (component map, one turn as a sequence diagram, deployment topology, session states, the
database and the web page), read the handbook's [architecture page](../handbook/architecture.md). This page keeps
the short overview below and its legend.

```mermaid
flowchart LR
    subgraph Browser
        UI["Vue UI<br/>upstream/web/src/sprintforge"]
    end

    subgraph Box["Server or box"]
        Edge["Edge<br/>controller/edge.py<br/>(Vite dev server /gw proxy in development)"]
        GW["Gateway<br/>controller/gateway.py<br/>exam flow: interview.py"]
        BE["Lip-sync backend<br/>upstream/src/server/app.py"]
        Data[("SQLite and JSON sessions<br/>see data-storage.md")]
    end

    subgraph Engines["Local engines"]
        LLM["Ollama<br/>controller/ollama_client.py"]
        ASR["Speech recognition<br/>controller/asr_engines.py"]
        TTS["Speech synthesis<br/>Kokoro voices"]
    end

    UI -->|"page, /gw/* calls"| Edge
    UI -->|"WebRTC offer, talk control"| Edge
    Edge -->|"/gw/* routes"| GW
    Edge -->|"/offer, /is_speaking, /interrupt_talk"| BE
    BE -->|"/tts, /asr, chat"| GW
    GW --> LLM
    GW --> ASR
    GW --> TTS
    GW --> Data
```

## Legend

- SprintForge-owned: everything in `controller/`, `upstream/web/src/sprintforge/`, and the backend
  additions listed in CONTRACT.md section 6 (clip playback, session limits, disclosure stamp).
- Vendored: the rest of `upstream/` (Kedreamix Linly-Talker-Stream, Apache-2.0), including the
  lip-sync avatars under `upstream/src/avatars/`.
- External runtimes, not in this repo: Ollama, the faster-whisper and Kokoro model files.
- Professor routes (`/gw/*` other than the student allowlist) need the professor cookie set by the
  edge; the student routes are listed at the top of `controller/edge.py`.
- Demo mode in the browser does not call the gateway (see the docstring at the top of `controller/gateway.py`).

## Where to go next

- Full architecture with six diagrams: [docs/handbook/architecture.md](../handbook/architecture.md)
- Code by concern: [controller/CONTEXT.md](../../controller/CONTEXT.md)
- UI and backend files: [upstream/CONTEXT.md](../../upstream/CONTEXT.md)
- Stores and student-data tiers: [data-storage.md](data-storage.md)
