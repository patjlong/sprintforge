# How to add a gateway route

Owner: TO ASSIGN

Written 2026-11-24 from the source. Use this when the page needs new data or a new action from the server.

## How a request reaches your code

1. The browser calls `/gw/<path>` (always through `upstream/web/src/sprintforge/api.js`).
2. The edge (`controller/edge.py`, `dispatch`) strips `/gw` and forwards to the gateway on 127.0.0.1:38100. A path
   on the student allowlists (`STUDENT_GW_GET`, `STUDENT_GW_IMAGE`, `STUDENT_GW_POST`, near the top of `edge.py`)
   is open to students. **Every other path needs a signed-in professor**, with no extra code. Every POST must carry
   the header `X-SprintForge: 1`, or the edge refuses it.
3. The gateway (`controller/gateway.py`, class `Handler`) checks the internal secret (`parse_request`), works out
   who is asking (`principal`), then runs a long if/elif chain:
   - GET routes: `do_GET`;
   - JSON POST routes: `interview_post` (called from `do_POST`);
   - raw uploads (audio, files): the top of `do_POST`.
4. Ownership: call `self.own_session(who, session_id)`, `self.own_course(...)` or `self.own_bank(...)` before you
   touch a record. A record that belongs to another professor raises `NotYours` (`controller/ownership.py`) and
   answers **404**, so a professor cannot even learn that it exists.

## Worked example (illustrative, not in the code)

A professor-only route that returns how many turns a saved session has: `GET /gw/interview/turn_count?id=...`.

1. In `do_GET`, add the path to the tuple of report routes at the top that call `self.own_session(who, ...)`, so
   another professor's session answers 404.
2. Add a branch to the chain, next to `/interview/session`:

   ```python
   elif parsed.path == "/interview/turn_count":
       session = engine.get(query.get("id", ""))
       self.json_response(200, {"turns": len(session["turns"])})
   ```

3. In `api.js`, add a method to `liveApi` that calls `fetch('/gw/interview/turn_count?id=' + q(id))` and returns
   `readJson`. For a POST, pass `headers: SF_HEADER`.
4. If the page calls it in Demo mode too, add a method with the same name to `upstream/web/src/sprintforge/demo/demoApi.js`, or the demo breaks.
5. Do not touch the edge: a route that is not on a student allowlist is professor-only already.

For a **student** route instead, also add the full `/gw/...` path to `STUDENT_GW_GET` or `STUDENT_GW_POST` in
`controller/edge.py`, and make the handler check the session id the student sent (session ids are 128 random bits,
which is what keeps student routes safe; see `controller/recordings.py`).

## Tests to add and run

- `controller/test_http_api.py` starts the real `gateway.Handler` on a free port with a fake gateway. Add a test that
  calls your route, checks the JSON, and checks the refusals (bad id is 400, unknown or someone else's record 404).
  `controller/tests/test_gateway_scoping.py` has examples of the ownership 404.
- For a student route, add a check to `controller/tests/test_edge.py` in the style of
  `test_gw_rewrite_and_student_gateway_routes`; for a professor route, assert the path is **not** in
  `edge.STUDENT_GW_POST` (see `test_the_professors_end_exam_is_not_a_student_route`).
- Run:

  ```
  python -B -m unittest discover -s controller -p "test_*.py"
  python -B -m unittest discover -s controller/tests -p "test_*.py"
  ```

- If you changed `api.js` or a page, run `npm test` in `upstream/web`.

## Warnings

- **Release-pinned files.** `controller/gateway.py` and `controller/edge.py` are release-pinned (listed in
  [controller/CONTEXT.md](../../../controller/CONTEXT.md), Rules). Tick the box in the PR template. Pinned file
  hashes are also checked by the release kit's field probe, so the next release kit must be regenerated
  (`docs/team/STATUS.md`, release note). See [deployment.md](../deployment.md).
- **Export allowlist.** Every new non-test `controller/*.py` ships to the server
  (`deploy/ubuntu/export_allowlist.txt`) and goes through the scrub test. Put helpers in an existing module, or
  accept that the file ships. Name test files `test_*.py`.
- **Never expose the backend's control routes.** `/human`, `/asr`, `/play_clip` and the others in the edge's
  `NEVER` set must stay unreachable from a browser.
- No student data in logs: log event names and counts, never answer text.

## PR checklist

- [ ] Route added in the right chain, ownership checked before any record is read.
- [ ] Student route: on the edge allowlist and tested in `controller/tests/test_edge.py`. Professor route: not on it.
- [ ] `api.js` (and `upstream/web/src/sprintforge/demo/demoApi.js` if Demo mode calls it) updated.
- [ ] HTTP test added; both controller suites and `npm test` pass; results pasted in the PR.
- [ ] Release-pinned box ticked; the admin guide or contract updated if operators need to know.
- [ ] Invented data only in tests and screenshots.
