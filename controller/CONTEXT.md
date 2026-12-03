# controller/ routing

The Python app: gateway, exam flow, data and box operations, in one flat folder plus `tests/`. Open the
module for your concern, then its `test_*.py`. Load nothing else unless it is named.

## Module map by concern

| Concern | Modules |
|---|---|
| HTTP and access | `gateway.py`, `edge.py`, `network_policy.py`, `tls_ca.py`, `ownership.py` (who sees which professor records), `upload_limits.py` |
| Professor sign-in | `prof_accounts.py` (accounts and passwords), `prof_ticket.py` (one-time sign-in tickets) |
| Exam flow | `interview.py`, `decision.py`, `question_rules.py`, `question_list.py`, `question_drafts.py`, `attainment.py`, `session_report.py`, `recordings.py`, `demo_content.py` |
| Data | `db.py`, `store.py`, `feedback_store.py`, `consent.py`, `identity.py`, `catalog.py` |
| Box ops | `sfctl.py`, `governor.py`, `selftest.py`, `station_runtime.py`, `station_ports.py` (ports by profile), `storage_capacity.py`, `usb_save.py`, `sf_paths.py`, `instance_config.py` |
| Models and voice | `ollama_client.py`, `model_route.py`, `asr_engines.py`, `cpu_voice.py`, `router_eval.py` with `router_eval.json` (the router's invented cases) |
| Course materials | `materials_md.py`, `materials_routes.py` |
| Desktop app window | `app_launcher.py`, `app_window.py` |
| Avatar builds at runtime | `catalog.py` starts `make_pixel_avatar.py`, `make_sprite_avatar.py` or `make_idle_avatar.py` as a child process when a professor adds an avatar; they use `pixel_art.py`, `pixel_likeness.py`. `pixel_moves.py` (interview) and `pixel_feedback.py` (gateway) run in the turn path. |
| Avatar art run by hand | `make_puppet_avatar.py`, `make_puppet_cutout.py`, `make_exam_backgrounds.py`, `remove_avatar_blinks.py` (repairs idle loops built with painted blinks; see its docstring) |
| Laptop-only (excluded from the export) | `build_demo_fixtures.py`, `bench_hosts.py`, `benchmark_cpu_*.py`, `smoke_cpu_exam.py`, `retrieval_agent.py` |
| Smoke test that still ships | `verify_linly_webrtc.py` (unused at runtime; see the handbook known issues) |

Professor exam report: `session_report.py` (routes in `gateway.py`) with `test_session_report.py`; the
professor-only access test is in `tests/test_edge.py`; the UI button is in
`upstream/web/src/sprintforge/SessionsTab.vue` (`api.reportUrl` in `api.js`).

Ports, commands and box facts are not restated here: see [CONTRACT.md](../deploy/ubuntu/CONTRACT.md)
sections 3, 9 and 10, and the handbook [admin-guide.md](../docs/handbook/admin-guide.md).

## Release-pinned files

Edits to these change what the class server runs. Say so in the PR (the template has a line for it).
`tools/agent_check.py` keeps this list equal to the one in `.github/review-rules.yml`.

- `controller/edge.py`
- `controller/gateway.py`
- `controller/interview.py`
- `controller/selftest.py`
- `controller/sfctl.py`
- `controller/store.py`
- `db/migrations/`

## Rules

- Every new `controller/*.py` ships to the box (export allowlist line 15,
  [export_allowlist.txt](../deploy/ubuntu/export_allowlist.txt)) and goes through the scrub test,
  except the files excluded on allowlist lines 21-29 (tests and the laptop-only row above). New tooling
  belongs in `tools/`, not here.
- Only `*.py` and `router_eval.json` ship from this folder, so this `CONTEXT.md` never reaches the box.
- Feature and HTTP tests go in `controller/test_*.py`. Slow box and runtime tests go in `controller/tests/`.
- Student data in tests is invented (JAC numbers like 000000001). Never commit `runtime/` output.

## Tests

```
python -B -m unittest discover -s controller/tests -p "test_*.py"
python -B -m unittest discover -s controller -p "test_*.py"
```

The second command is the fast feature suite that CI also runs. See
[CONTRIBUTING.md](../CONTRIBUTING.md) "Tests" for the full list.

## Related

- What each table and column means: [data-dictionary.md](../docs/handbook/data-dictionary.md)
- Database tables and migrations: [db/README.md](../db/README.md)
- Where each store lives: [docs/architecture/data-storage.md](../docs/architecture/data-storage.md)
- Request path and turn sequence: [architecture.md](../docs/handbook/architecture.md)
