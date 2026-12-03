# How to add or change a UI screen

Owner: TO ASSIGN

Written 2026-11-24 from the source. Use this for any change to the student page or the professor console.

## Where the page lives

All SprintForge UI source is in `upstream/web/src/sprintforge/`. The rest of `upstream/web` is the vendored
Linly-Talker page; leave it alone. Edit source only: `upstream/web/dist` is build output and is not in git.

| You want to change | Open |
|---|---|
| The header, the role chooser, professor sign-in | `SprintForgeShell.vue`, `RoleChooser.vue`, `ProfessorSignIn.vue` |
| The student exam screen | `StudentView.vue` (large: search it, do not read it whole) |
| A professor tab | `ProfessorView.vue`, then the tab: `SetupTab.vue`, `BanksTab.vue`, `AvatarsTab.vue`, `LiveTab.vue`, `SessionsTab.vue` |
| A call to the server | `api.js` (and `upstream/web/src/sprintforge/demo/demoApi.js` for Demo mode) |
| Colors, focus outline, reduced motion | `theme.css` (light and dark tokens) |

There is no router library: the hash picks the role (`roleChoice.js`) and the professor tab
(`profRules.js`, `tabFromHash`, so `#/professor/banks` opens Question banks). Logic that can be a pure function goes
in its own `.js` file with a `*.test.js` beside it (for example `studentGuards.js`, `profRules.js`): that is much
easier to test than a component.

## Worked example (illustrative)

Add a "Questions answered: N of M" line to the student screen.

1. In `StudentView.vue`, the session state already carries `question_number` and `question_total` (they come back
   from every answer). Add a `computed` that formats the line, and show it in the template next to the progress.
2. Use plain words a student understands. Never show anything that looks like a grade or score:
   `controller/test_no_grade_words.py` scans the page templates and fails on grade words.
3. If the line should be read by screen readers, follow the existing live regions (search for `aria-live`); see
   `docs/accessibility.md`.

## The studentFlow.test.js rule

`studentFlow.test.js` does not mount the component. It reads the `<script setup>` text of `StudentView.vue`, strips
the imports and runs it with stand-ins passed by name (the `mocks` object in its `fixture` function). So:

- **A new import in `StudentView.vue` needs a stand-in in `mocks`**, with the same name, or every test fails with a
  ReferenceError.
- **A new function or ref you want to test must be added to the `return { ... }` list** at the end of the
  `new Function(...)` source in the same test file.
- The same test reads `SprintForgeShell.vue` and `BanksTab.vue`, so it is the test to update for those files too
  (see [upstream/CONTEXT.md](../../../upstream/CONTEXT.md)).

`shellMount.test.js` mounts the real shell with a plain renderer; it catches template errors in the shell.

## Tests and build

From `upstream/web`:

```
npm test
```

Then build the page the way the class server gets it (from source: `deploy/ubuntu/build_dist.py` sets the box flag):

```
CONFIG_FILE=config_poc.yaml VITE_SF_BOX=1 npm run build
```

On Windows PowerShell set the two variables with `$env:CONFIG_FILE = 'config_poc.yaml'` and `$env:VITE_SF_BOX = '1'`
first. The box build leaves out the developer brainstorm console and always runs Live. Also run
`python tools/team.py test` once before the PR.

## Warnings

- **The built page ships.** A release regenerates every hashed page file, so the release kit's pinned file list must be
  regenerated (`docs/team/STATUS.md`, release note; [deployment.md](../deployment.md)).
- Do not add files under `upstream/web/public/`: they are copied into the build and ship to the server.
- Demo mode: if your screen calls a new API method, give `upstream/web/src/sprintforge/demo/demoApi.js` the same method.
- The page must work at phone width and with the keyboard alone; check focus order and labels.

## PR checklist

- [ ] Source edited under `upstream/web/src/sprintforge/` only.
- [ ] `studentFlow.test.js` mocks and return list updated if `StudentView.vue` changed.
- [ ] `npm test` passes; the box build succeeds; `controller/test_no_grade_words.py` passes.
- [ ] Screenshot in the PR, with invented data only.
- [ ] Keyboard and screen reader behaviour checked by hand, or the PR says it was not.
