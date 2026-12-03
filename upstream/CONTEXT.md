# upstream/ routing

Vendored Kedreamix Linly-Talker-Stream (Apache-2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE)),
304 tracked files. Most of it is upstream code; load only the section for your task.

SprintForge-owned parts:

- `web/src/sprintforge/` (41 files): the student and professor UI.
- The backend additions listed in [CONTRACT.md](../deploy/ubuntu/CONTRACT.md) section 6
  (`src/server`, `src/avatars`).

## Rules

- Edit source, never a build output (`web/dist` is generated and ignored).
- Never add files under `web/public/` (it is copied into dist) or `src/**` (it ships to the box).
  This is why this file sits at `upstream/` and nowhere deeper.
- Licenses for vendored parts: [THIRD-PARTY-NOTICES.md](../THIRD-PARTY-NOTICES.md).

## SprintForge UI

Open first, then only the one component your task names:

1. `web/src/sprintforge/SprintForgeShell.vue`: app root: header, then the student or professor view.
2. `web/src/sprintforge/StudentView.vue`: the student exam screen (about 77 KB: search it, do not read
   it whole). Test: `studentFlow.test.js`; hands-free turns also `voiceTurn.test.js`.
3. `web/src/sprintforge/ProfessorView.vue`: professor console; each tab is its own `*Tab.vue`.
4. `web/src/sprintforge/SessionsTab.vue`: professor review of saved sessions and the exam report.
5. `web/src/sprintforge/api.js`: every call to the gateway.
6. `web/src/sprintforge/voiceTurn.js`: hands-free answer turns. Test: `voiceTurn.test.js`.

`studentFlow.test.js` reads the source of `StudentView.vue`, `SprintForgeShell.vue` and `BanksTab.vue`,
so it is the test to update for any of those three.

## Backend

Open first:

1. `src/server/app.py` and `src/server/server.py`: backend entry and server setup.
2. `src/server/routes/clip.py`: clip playback (CONTRACT.md section 6).
3. `src/avatars/factory.py` and `src/avatars/clips.py`: avatar selection and pre-rendered clip playback.
4. `src/tts/factory.py`, `src/asr/factory.py`, `src/llm/factory.py`: engine selection.
5. `config/config_box.yaml`: the box configuration (the only config file that ships).

Backend tests: `upstream/tests/test_backend_hardening.py`, `upstream/tests/test_clip_queue.py`.

## Frontend checks

Run from `upstream/web` after `npm ci --ignore-scripts --no-audit --no-fund`:

```
npm test
npm run build
```

`npm test` runs every page test (`src/sprintforge/*.test.js`) and the launcher test
(`tests/*.test.mjs`); CI runs the same script, so a new test file is picked up without a workflow edit.
CI builds with `CONFIG_FILE=config_poc.yaml` and `VITE_SF_BOX=1`. The full CI list is in
[CONTRIBUTING.md](../CONTRIBUTING.md) "Tests".

## Do not load unless the task names it

`README_zh.md`, `FAQ.md`, `src/avatars/ernerf/`, `src/avatars/musetalk/whisper/`.
