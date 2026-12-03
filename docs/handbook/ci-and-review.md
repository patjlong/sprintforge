# CI and pull request review

Updated 2026-11-24. Owner: TO ASSIGN (the teammate who looks after CI writes their name here).

What runs on every pull request, how to read the one review comment it leaves, and how to change the rules.

**Evidence.** Everything on this page is from source (the workflow files and `tools/pr_review.py`). The
workflows were validated locally only, on 2026-11-24, on a Windows laptop with Python 3.12.10: PyYAML parsed all
three files, the structural tests in `tests/test_team_pr_review.py` passed, the 114 tests in
`tests/test_team_pr_review.py` and `tests/test_team_data_scan.py` passed (234 in all `tests/test_team*.py`), and
a local simulation of the summary and posting steps (with a dry run, nothing sent) gave the expected comment.
The secrets job's commands were run on the laptop with gitleaks 8.30.1 against invented test repositories (see
the Secrets row). The posting job's artifact fetch was tested only with a fake `gh` in the unit tests. ruff was
not run for this change. **No GitHub Actions run of these workflows has been observed yet**, so nothing here
about how GitHub behaves (permissions, artifacts, the artifact API, job outputs, the AI action) has been seen
working. The first real PR will be the first
run; read its log before trusting any row of the comment.

The split into a checking workflow and a base-side posting workflow (KI-44, 2026-11-24) was also checked on the
laptop only (Windows, Python 3.12): PyYAML 6.0.3 parsed all four workflow files, and the 107 tests in
`tests/test_team_pr_review.py` (identity checks, refusals and the posting path, all with a fake `gh`) passed,
261 in all `tests/test_team*.py`. No live GitHub run was possible
from the laptop, so `workflow_run`, the `ai-review` environment, the jobs API and the compare-diff download have
not been seen working; everything this page says about how GitHub treats them is from GitHub's documentation.

The one-PR run association, the base branch recheck, the per-job permissions in `pr-review.yml` and the
[Trust boundary](#trust-boundary) section (Codex re-vote 2, 2026-11-24) were checked on the same laptop only:
PyYAML parsed every workflow file and the 119 tests in `tests/test_team_pr_review.py` passed (273 in all
`tests/test_team*.py`). Whether GitHub always fills a same-repository run's `pull_requests` list is from its
documentation, not observed; if it comes back empty, the poster refuses and nothing is posted.

Moving the last recheck after the comment lookup and the private-repository fork settings (Codex re-vote 3,
2026-11-24) were checked on the same laptop only (Python 3.12): the 123 tests in `tests/test_team_pr_review.py`
passed (277 in all `tests/test_team*.py`), including four new tests that failed before the change. The
setting names are from GitHub's documentation, not from this repository or its settings pages.

## The four workflows

| Workflow | When it runs | What it does |
|---|---|---|
| [fast-checks.yml](../../.github/workflows/fast-checks.yml) | every PR push, and pushes to `main` | ICM routing check, agent docs check (once it exists), the `tests/test_team*.py` suites, the docs truth test, the `controller/test_*.py` suites, and `npm test` for every page test |
| [team-checks.yml](../../.github/workflows/team-checks.yml) | PRs and pushes to `main` that change more than Markdown | Python suites on Ubuntu and Windows (installer, controller, features), `npm test` plus the box build, and `cargo test` for `tools/kitlint` and `tools/sfopen` (laptop only, Windows, 2026-11-24: kitlint 12 + 14 tests, sfopen 18 + 17 tests, all passing; not yet run on Ubuntu, and sfopen is a Windows launcher with Windows-only code paths) |
| [pr-review.yml](../../.github/workflows/pr-review.yml) | every PR push | the review gate below: one read-only job per check and a read-only `summary` job that decides the gate. No job here has a write token or a secret |
| [pr-review-post.yml](../../.github/workflows/pr-review-post.yml) | when a PR review run completes (`workflow_run`), always from the default branch | identifies the PR from GitHub's metadata, runs the optional AI review, and posts the one sticky comment |

`npm test` is defined in `upstream/web/package.json`. It runs every `src/sprintforge/*.test.js` file and the
launcher test in `upstream/web/tests`, so a new test file is picked up without editing a workflow. On a laptop,
`python tools/team.py test` runs the same command (laptop only, 2026-11-24: 195 tests, all passing).

REVIEW.md section 6 recorded team-checks as red for runner-environment reasons in Sprint 3. That was not
rechecked for this page.

Every action in the four workflows is pinned to a full commit SHA with its release tag in a comment (see
[Updating a pinned action](#updating-a-pinned-action)).

## Trust boundary

**Push access to this repository is the control.** Anyone who can push a branch here can open a same-repository
PR whose `pr-review.yml` (or any other `pull_request` workflow) is rewritten to ask for `contents: write`,
`pull-requests: write` or a repository secret, and that code runs with the repository's token before anyone
reviews it. No workflow file can prevent this: under `pull_request` GitHub runs the PR's own copy of the file
(from GitHub's documentation, not observed on this repository). The workflow split below protects the posting
token and the AI key from the PR's checks as written; it does not stop a person with push access from writing
a new job. So:

- **Only trusted maintainers get write (push) access.** That means the owner (Pat) and the collaborators he
  adds. Only the owner adds collaborators. A collaborator with write access is trusted with the repository's
  workflow token, the same as with merging.
- **Everyone else contributes from a fork.** In a public repository a `pull_request` run for a fork PR gets a
  read-only token and no secrets, whatever its workflow file asks for (from GitHub's documentation). In a
  private repository that holds only while the admin keeps the two fork settings below turned off. Fork PRs get
  every check and no posted comment; the result is on the `summary` job page.
- **Admin settings** (a repository admin sets these in GitHub; none can be set from a PR, and this page does not
  know whether they are set yet):
  - Settings, Actions, General, **Workflow permissions**: "Read repository contents and packages permissions"
    (read-only by default), and **untick "Allow GitHub Actions to create and approve pull requests"**. Jobs that
    need more ask for it in the file (`pr-review-post.yml` `post`); `pr-review.yml` asks for `contents: read` at
    the top and again on every job.
  - Settings, Actions, General, **Fork pull request workflows from outside collaborators**: require approval
    (for all outside collaborators, not only first-time contributors), so a maintainer reads a fork PR's
    workflow changes before it runs.
  - **If the repository is private** (this page does not know whether it is): Settings, Actions, General,
    **Fork pull request workflows in private repositories**: keep **"Send write tokens to workflows from fork
    pull requests"** and **"Send secrets to workflows from fork pull requests"** turned off. With either one on,
    a fork PR's own copy of `pr-review.yml` runs with a write token or the repository's secrets, and the fork
    boundary above is gone. If "Run workflows from fork pull requests" is on, also tick "Require approval for
    fork pull request workflows". These settings exist only for private (and internal) repositories.
  - **Where the setting names come from.** None of these names is in this repository's code; they are from
    GitHub's documentation as known on 2026-11-24 (inferred: not checked against this repository's settings
    pages, which nobody on the laptop can open). "Read repository contents and packages permissions", "Allow
    GitHub Actions to create and approve pull requests", the four private-repository fork checkboxes, "Require
    review from Code Owners", "Required reviewers" and "Prevent self-review" match that documentation. The
    approval heading and the option "Require approval for all outside collaborators" are the least certain:
    GitHub has reworded them before (for example "external contributors" in place of "outside collaborators"),
    so pick the option that requires approval for every contributor without write access, whatever it is
    called.
  - **Branch protection on `main`**: require a pull request, review from Code Owners and the `summary` check
    (see [Owners and branch protection](#owners-and-branch-protection)).
  - **The `ai-review` environment**: required reviewers with **Prevent self-review** ticked, deployment branches
    limited to the default branch, the key stored only there (see
    [The optional AI review](#the-optional-ai-review)).

## How the two review workflows split the work

The PR's code (its tests, its build, its copy of the review tools, vendored `upstream/` code) is untrusted. Under
the `pull_request` trigger GitHub also reads the workflow file from the PR's merge commit, so anyone who can push
a branch to this repository can rewrite `pr-review.yml` before anyone reviews it (KI-44). So the work is split
across two workflows:

1. **`pr-review.yml` (trigger `pull_request`) holds nothing worth stealing.** Every job has the read-only token
   (`contents: read`), no secret and no environment. Checkouts keep no credentials
   (`persist-credentials: false`). Each check job uploads exactly one file as an artifact named
   `findings-<check id>`, for example `findings-secrets` holding `secrets.json`. The test
   `test_pr_review_holds_no_write_token_and_no_secret` fails if a write permission, a `secrets.` expression or an
   `environment:` comes back into this file.
2. **The `summary` job is read-only and decides the gate.** It downloads the artifacts, validates them (below),
   reads each check job's own result from GitHub (`needs`), writes the whole summary to its job summary page, and
   fails on a hard rule. It runs the PR's own copy of `tools/pr_review.py`, so a PR that edits the gate code (or
   this workflow) can make it pass; Code Owner review of `.github/` and the gate code is what stops that (see
   [Owners](#owners-and-branch-protection)). Reviewers always find the full result there, also for a fork PR and
   also when no comment is posted.
3. **`pr-review-post.yml` (trigger `workflow_run`, type `completed`, on the workflow named `PR review`) does the
   privileged work.** GitHub runs a `workflow_run` workflow from the default branch whatever the PR changed, so
   this file and the code it runs are the merged, reviewed versions (from GitHub's documentation, not observed on
   this repository). Its top-level permissions are empty and each job asks for what it needs. Every checkout is
   `github.sha`, the default branch commit the file came from; no job checks out, builds or runs the PR's code.
   - `identify` (`actions: read`, `contents: read`, `pull-requests: read`) runs the default branch's
     `tools/pr_review.py identify` and writes only checked values as job outputs (see Identity below).
   - `ai-review` is optional, read-only and behind the `ai-review` environment (see
     [The optional AI review](#the-optional-ai-review)).
   - `post` (`actions: read`, `contents: read`, `pull-requests: write`: the only write permission in either
     workflow) runs the default branch's `tools/pr_review.py publish-run` with the runner's root-owned
     `/usr/bin/python3 -I -S` (no environment variables, no site-packages, no current folder on the import
     path), `/usr/bin/gh` by absolute path, PATH fixed to `/usr/bin:/bin` and a fresh gh config folder. It checks
     the identity again, downloads the finished run's `findings-*` artifacts and its own run's
     `findings-ai-review` through the API, validates them as untrusted data, applies each job's result from the
     jobs API, renders the comment with the default branch's code, checks the PR's head once more, and posts it
     with the verified send below. Its verdict must agree with the `summary` job's result (success means PASS or
     WARN, failure means FAIL); if not, it still posts the comment with a bold warning and fails (exit 6).
4. **The PR that adds `pr-review-post.yml` gets no posted comment.** A `workflow_run` workflow takes effect only
   once its file is on the default branch, so it does not run for the PR that adds it, nor for any PR before that
   merge. Read that PR's `summary` job page instead. Any later change to the poster likewise applies from the
   first PR review run after the change is merged.

**Identity: which PR a run belongs to** (`verify_run` in `tools/pr_review.py`). The `workflow_run` event gives
the poster only the finished run's id. Everything else comes from GitHub's API, never from an artifact:

- the run (`repos/<repo>/actions/runs/<id>`) must have event `pull_request`, workflow file
  `.github/workflows/pr-review.yml` (so a PR that adds another workflow named `PR review` is refused), this
  repository, status `completed` and a full 40 character head commit;
- its head repository must be this repository; a fork PR is skipped (exit 0, nothing posted). The `identify`
  job's `if:` already skips forks before any code runs;
- a run that ended `cancelled` (a newer push cancelled it) is skipped;
- the PR comes only from the run's own `pull_requests` list (the same list the `workflow_run` event carries).
  It must name exactly one PR, whose head commit is the run's, whose head and base repositories are this one and
  which names its base branch: that branch is the base the run tested. An empty list or more than one PR is a
  refusal (exit 2, nothing posted). There is no search by commit (`repos/<repo>/commits/<sha>/pulls`): another
  branch can point at the same commit, so a search could bind the findings to the wrong PR;
- the PR (`repos/<repo>/pulls/<n>`) must be open, target this repository, come from this repository, still have
  the run's head commit and still target the base branch the run tested. If it has a newer commit, the run is
  stale and is skipped: the newer run posts. If it was retargeted to another branch, it is refused: the findings
  were for the old base. `publish-run` checks all of this again (the run's one-PR association, then the PR's
  state, head commit, base branch and repositories) after it has listed the PR's existing comments and
  immediately before the one POST or PATCH (`recheck_run`; see
  [How the comment is posted](#how-the-comment-is-posted-and-why-it-never-double-posts) for the window that
  remains);
- job results come from `repos/<repo>/actions/runs/<id>/jobs` (latest attempt). `timed_out` and other unusual
  conclusions count as failure, and a job name seen twice counts as failure unless every copy succeeded.

A findings file cannot name a PR, a commit or a base branch: an unknown key rejects the file, and the commit and
base branch in the comment come from the API. `identify` writes `ok=no` and exits 0 for a skip and 2 for a
refusal.

**How the `post` job fetches the findings.** An artifact zip is refused (and its check FAILs with the reason)
when it was uploaded more than once, has expired, is over 1 MiB plus 64 KiB, holds more than one entry, holds a
folder, a symbolic link or an encrypted entry, unpacks to more than 1 MiB, or has an entry name that is not
lowercase letters, digits and hyphens followed by `.json` (so `..`, `/`, `\`, a drive letter or a subfolder are
all refused). The entry name is never used as a path beyond that check. An artifact that is not named
`findings-<known check>` is listed under "Reports refused" and not downloaded. The AI review row is read only
from the poster's own run: a `findings-ai-review` uploaded by the PR review run counts as unknown there. If the
listing itself fails, the job sends nothing (exit 2). In that step PATH is set to `/usr/bin:/bin`, the shell is `/usr/bin/bash`, every
program is named by absolute path, and `tools/pr_review.py` calls `/usr/bin/gh` with the same fixed PATH. That
`gh api .../actions/artifacts/<id>/zip` follows GitHub's redirect and writes the zip, and that
`/usr/bin/gh` is where the runner image installs gh, are inferred from documentation, not observed on a run.

**How findings are validated** (`collect_reports` in `tools/pr_review.py`, used by both `summary` and `post`):

- each artifact folder must be named `findings-<id>` for a check id listed in `.github/review-rules.yml` (the
  default branch's copy, in the `post` job) and hold exactly one file, `<id>.json`; anything else is refused;
- the file's `check` field must equal `<id>`, so no file can speak for another check;
- a check reported more than once, a file over 1 MiB (4 MiB for all of them), a symbolic link, a file that is
  not UTF-8 JSON, or one that breaks the schema (known keys and types, at most 2,000 findings, length limits on
  every text) makes that check FAIL with the reason in its row;
- a folder or file that names no known check is not read and is listed under "Reports refused";
- a required check passes only when its own job ended `success` and its report does not say FAIL. A job's
  result comes from GitHub, so no uploaded file can turn a failed job into a pass. Because artifact names are
  unique within a run, a second upload under a check's name makes that check's own upload fail, which fails its
  job (inferred from the upload-artifact v4 documentation, not observed).

**What is still trusted, and why.** The findings and the job results come from `pr-review.yml`, which
the PR controls, so a PR that rewrites its own checks can still make them report PASS. The posting workflow
protects the write token and the AI key, not the verdict. What protects the verdict is review: Code Owner review
of `.github/` and the gate code, made mandatory by branch protection (an admin setting, see
[Owners](#owners-and-branch-protection)). Fork PRs get every check, a read-only token and no comment. A person
with push access can also add a job that asks for a write token; the control for that is who gets push access
(see [Trust boundary](#trust-boundary)).

Why the `post` job does not use `actions/download-artifact`: its extractor (the pinned v4.3.0, and v8.0.2 by
the same reading) strips only leading `../` from a zip entry name. An entry such as
`a/../../../../../../.local/bin/gh` passes unchanged and is written outside the target folder, for example to
`/home/runner/.local/bin/gh`. That was confirmed by running the sanitizer taken from the bundled code; it was
not exercised on a runner. A job that runs the PR's code (a test, the build, a compromised npm dev dependency)
could get such a zip uploaded, and `~/.local/bin` is believed to come before `/usr/bin` on the runner's PATH
(inferred, not observed), so a planted `gh`, `cat` or `sha256sum` would have run with the write token. The
earlier mitigation (a sha256 of the base tools before and after the download, and the root-owned Python) did
not stop that, because the recheck itself ran a PATH-resolved `cat` and the poster ran a PATH-resolved `gh`.
What now stands in its way: nothing untrusted is written to disk in the `post` job before the base code runs,
the base code writes only checked plain file names into a new folder, and every program in that step is named
by absolute path with PATH fixed. The read-only `summary` job still uses `actions/download-artifact`; it holds
no write token and already runs the PR's own code, so a crafted zip gains nothing there.

The `summary` verdict that `post` compares against is the `summary` job's conclusion from the jobs API (success
or failure), not a job output. A missing, skipped or cancelled `summary` job counts as a disagreement.

## The review gate, check by check

Each check job writes one findings file. The `summary` job puts them in one table. PASS and SKIP are fine, WARN
needs a person to read it, FAIL blocks the gate. A required check that never reported, or whose job did not end
`success` (it crashed, was cancelled or failed), counts as FAIL, so a broken job cannot hide a problem.

| Row in the comment | Job and what runs | Fails on | Warns on |
|---|---|---|---|
| Policy | `policy`: `tools/pr_review.py policy` on the PR event and the diff | a base branch other than `main` or an integration branch; an applied migration edited, renamed or deleted; a new migration that skips a number; a file in `db/migrations/` not named `NNN_name.sql` with exactly three digits | an integration base branch; release-pinned files changed with the template's Yes box unticked; sfctl subcommands changed without `deploy/ubuntu/CONTRACT.md` or the admin guide; a new non-test `controller/*.py` (it ships to the box: check `deploy/ubuntu/export_allowlist.txt`); migrations without a data dictionary change; an em or en dash in added Markdown; a changed `.gitleaks.toml`, `.gitleaksignore` or `.gitattributes` (any folder) |
| Python lint | `lint-python`: ruff 0.17.4, rules F and E9, over `controller`, `tools`, `deploy/ubuntu` and `tests` | more findings than the count recorded in `.github/review-rules.yml`, or more of one rule code than its recorded count (all findings are then listed, old ones too) | nothing: at or under that count the row is PASS, its note gives the count, and the old findings are not listed |
| Web syntax and box build | `lint-web`: `node --check` on every page script, then `npm run build` with `VITE_SF_BOX=1` | a syntax error or a failed build | |
| Tests | `tests`: the fast suites, the docs truth test, `npm test` | any failing suite | |
| Docs routing | `routing`: `tools/icm_check.py` and `tools/agent_check.py` | a failure in either | agent_check not in the tree yet |
| No grade words | `grade-words`: `controller/test_no_grade_words.py` | screen text that reads like a grade | |
| Secrets | `secrets`: gitleaks 8.30.1 (release binary, sha256 checked before use), twice: on the PR's commits, and on the PR's net added lines through `gitleaks stdin`, both with gitleaks' default rules (never the PR's settings) | any gitleaks finding in either scan (shown as rule, file and line, or "net diff"; the value is redacted) | |
| Invented data only | `data`: `tools/data_scan.py` on the PR's added lines and files | a nine digit number that looks like a real JAC card number next to JAC or student words or in a CSV; a JMU email address; a CSV, spreadsheet or recording added, renamed or copied to a path outside `docs/demo-uploads/` (a renamed file is scanned in full); a private key header; a token with a known prefix | a nine digit number with no student context; a private key header inside a test file; a long literal assigned to a secret-like name |
| Benchmarks | `bench`: box build, `tools/bench_ci.py --quick`, then `tools/bench_check.py` against `benchmarks/baseline.json` | what bench_check fails on (counts, schema, bundle bytes) | timings (runners are noisy) |
| AI review (advisory) | `ai-review`: optional, see below | never fails the gate | |

Why two gitleaks scans: git mode reads `git log -p`, which prints no patch for a merge commit, so a line added
only while resolving a merge conflict is invisible to it. On a laptop with gitleaks 8.30.1 (2026-11-24), a token
added only in a merge resolution gave 0 findings in git mode and 1 in the net-diff scan. The net-diff scan gets
its lines from `tools/pr_review.py added-lines`, which skips each file's header by the diff's state, not by a
`+++` prefix, so an added line whose text starts with `++ ` is still scanned (laptop only, same day: the old
`grep` filter gave 0 findings for a token on such a line, the new one 1).

Why the scans ignore the PR's gitleaks settings: gitleaks loads `.gitleaks.toml` and `.gitleaksignore` from the
folder it scans and skips any line marked `gitleaks:allow`, so a PR could add a two-line allowlist and switch the
required check off. Both scans now run with `--config` pointing at a file the job writes outside the checkout
(`[extend] useDefault = true`, that is gitleaks' built-in rules), `--gitleaks-ignore-path` pointing at an empty
folder outside the checkout, and `--ignore-gitleaks-allow`. git mode still loads the scanned folder's own
`.gitleaksignore` whatever `--gitleaks-ignore-path` says, so the job deletes the working copies of
`.gitleaks.toml` and `.gitleaksignore` first (git mode reads history, so the scan itself loses nothing). Laptop
only, 2026-11-24, gitleaks 8.30.1, invented tokens: a test PR with an allowlist `.gitleaks.toml`, a
`.gitleaksignore` holding the fingerprints and a `gitleaks:allow` comment gave 0 findings in both scans with the
old commands and 2 in each with the new ones. Not yet seen on a runner. These files, and `.gitattributes`
(a `-diff` or `binary` line still hides a file's lines from data_scan and the net-diff scan), have code owners
and make the Policy row warn.

A finding never repeats a matched value. The comment replaces anything that looks like student data, a key,
a token (including JWT-shaped ones) or a home folder before it is posted.

The Benchmarks row is SKIP until `tools/bench_ci.py`, `tools/bench_check.py` and `benchmarks/baseline.json`
are in the tree, and the Docs routing row warns until `tools/agent_check.py` is.

## Reading the sticky comment

The gate leaves at most one comment on a PR, marked with `<!-- sf-review -->` at the top, and edits it in place
on every push. It is rendered by the default branch's tools (see
[How the two review workflows split the work](#how-the-two-review-workflows-split-the-work)). It holds:

1. **Gate**: PASS, PASS with warnings, or FAIL with the failed check names, plus the commit and base branch
   (both taken from GitHub's API, not from a findings file). If the default branch's verdict and the `summary` job's
   disagree, a bold line under the gate says so: treat the PR as failing until the CI owner has looked. This
   can happen legitimately when a PR changes the checks themselves (the default branch does not know a new
   check yet).
2. **Checks**: one row per check with its top five findings as `file:line` and a short message. A refused
   report shows `report rejected:` and the reason.
3. **Reports refused**: artifact folders or files that named no known check, if any.
4. **What changed, by area**: files and added or removed lines per area (areas are set in the rules file).
5. **Risk flags**: release-pinned files touched (and whether the template box was ticked), new migrations, new
   modules that ship to the box.
6. **Benchmarks**: the bench_check table from the runner. Runner numbers are not server numbers.
7. **Still to verify on the server**: a checklist chosen by which folders the PR touches. CI never runs on the
   Room 2011 server. Tick these only after a person checked on the server, and label the claim in the PR.
8. **AI review**: the optional model's notes, folded and shown as plain text in a code block. A person decides
   what to do with them.

The `summary` job writes the same table (rendered by the PR's own tools) to its job summary page on every run.
That page is where a fork PR's results show, and where to look when no comment was posted.

## How the comment is posted (and why it never double-posts)

Posting is an automated send, so `tools/pr_review.py publish-run` (the `post` job) follows the team's
message-verification rule. The laptop commands `publish --dry-run` and `post --dry-run` share the same code but
take their target from a `pull_request` event file.

1. The target comes from GitHub's metadata only (see Identity above): the repository in `GITHUB_REPOSITORY` and
   the PR number from the API. Anything else is refused or skipped before any findings are read.
2. It renders `comment.md`, reads it once, keeps those bytes, and computes their sha256. It refuses a body
   without the marker, of 60,000 characters or more, with a data_scan FAIL hit, or with an @mention, an inline
   or reference-style image, a link definition or an HTML media tag left in it. The rendering already puts a
   zero-width space after every `@` (so no text notifies anyone) and turns those images, definitions and tags
   (img, picture, source, video, audio, iframe, object, embed) into plain text, so the refusal is a second
   check. In the table rows, the refused-reports list, the risk flags and the Benchmarks note (all text from
   findings files, which jobs running the PR's code wrote), `<` and `[` outside code spans are escaped, so that
   text cannot add a link, a link definition or an HTML block. The commit and base line goes through the same
   escaping. The AI review's notes and the bench_check output are redacted and shown inside a fenced code block
   in their folded section, with every run of three backticks broken so nothing inside can close the fence: a
   planted `</details>`, heading, link or HTML tag in the model's text stays plain text inside the fold. A bare
   URL outside a code block still shows as a link; GitHub links those itself.
3. It logs the target and the hash, then looks for an existing comment that starts with the marker **and** was
   written by `github-actions[bot]` (a paginated listing, so it can take several requests). If that lookup
   fails, it stops without sending.
4. Then, and only then, it rechecks the PR (`recheck_run`): it reads the run again and requires the same one-PR
   association (same PR number, head commit, base repository and tested base branch), then reads the PR and
   requires it to be open, in and from this repository, at the run's head commit and still into the tested base
   branch. A newer commit or a closed PR is a skip (exit 0), anything else a refusal (exit 2); either way
   nothing is sent. Because this recheck comes after the comment lookup, a retarget or push while the comments
   were being listed is caught (Codex re-vote 3, tested with a fake `gh` that retargets the PR during the
   lookup).
5. It sends exactly once: PATCH that comment, or POST a new one, with a payload built from the same bytes.
6. It reads the comment back and compares the hash, and checks that the comment is on the same PR.
7. It prints `submitted:` after the send and `verified:` only after the read-back matches, then the two verdicts
   and whether they agree.

| Exit code | Meaning | What to do |
|---|---|---|
| 0 | verified, verdicts agree; or skipped (a fork, a cancelled or stale run, a closed PR), nothing sent | nothing; a skip says why in the log |
| 2 | refused, nothing sent | read the reason in the log (for example a run that is not this repository's PR review run, more than one PR for the head commit, a data_scan hit in the body, or a failed listing of the run's artifacts) |
| 3 | outcome unknown, nothing resent | open the PR and look; the next push (or a person rerunning the job) PATCHes the same comment |
| 4 | read back differs, nothing resent | open the PR, compare with the job log, and report it in the PR |
| 5 | refused by GitHub with a 4xx answer, nothing posted | read the HTTP status in the log; a 403 most likely means the workflow token lacks `pull-requests: write`, so check repository Settings, Actions, Workflow permissions (inferred, never observed) |
| 6 | posted and verified, but the base verdict and the `summary` verdict disagree | read both in the logs; the CI owner decides; do not merge past it without them |

Any non-zero exit fails the `post` job of the PR review comment workflow. That workflow runs on the default
branch, so its runs are not checks on the PR and cannot be required in branch protection (inferred from GitHub's
documentation). A red `post` therefore does not block a merge by itself: the disagreement shows as a bold line in
the comment, and the CI owner reads the `post` log. Exit 6 means the default branch's tools disagree with the
PR's (a PR that changes the gate code, or a new check the default branch does not know yet), and the CI owner
decides; any other exit is a posting problem, so fix its cause and rerun the `post` job or push again.

**The race that remains.** Between the last recheck (two API reads) and the POST or PATCH there is a short
window, typically one API round trip (inferred, not measured), in which the PR can still be retargeted, pushed
to or closed. GitHub's comment API has no conditional write that would refuse the send if the PR changed (as far
as this page knows; inferred from GitHub's REST documentation), so no poster can close this window. What can
happen inside it: the comment for the old head or base lands on the PR. Its commit and base line names the
commit and branch it was made for, so a reader can see it is stale. A push starts a new PR review run, which
updates the same comment. A retarget alone does not: `pr-review.yml` listens to `pull_request` with GitHub's
default activity types (opened, synchronize, reopened), and a base change is an `edited` event (from GitHub's
documentation, not observed), so the stale comment stays until the next push or until a person reruns the PR
review run. If the commit or base line in the comment does not match the PR, push again or rerun it.

It never retries on its own. Workflow concurrency cancels an older PR review run of the same PR when a new push
arrives; the poster skips a cancelled run and a run whose PR has a newer commit. Poster runs for the same head
branch wait for each other (`cancel-in-progress: false`), which makes two runs racing to create two comments
unlikely (not impossible: if it ever happens, the poster updates the oldest one from then on, and a person can
delete the other). While an AI review waits for its environment approval, later poster runs for that branch wait
too.

## Changing the rules

The rules live in [.github/review-rules.yml](../../.github/review-rules.yml). It is JSON with whole-line `#`
comments, so both YAML tools and the standard-library Python tools read it. Keep it that way.

- **Release-pinned list**: `release_pinned` must stay equal to the list in `controller/CONTEXT.md`
  (`tools/agent_check.py` compares them). `db/migrations/` is in `release_pinned_prefixes`.
- **Allowed base branches**: `base_branches` (fails otherwise) and `integrator_base_regex` (warns).
- **Invented JAC numbers**: add a new invented value to `data_scan.jac_allow_exact` only if it is invented.
  Prefer the existing forms: four leading zeros (`000000001`), nine equal digits, or `9000000NN`.
- **Areas and server checklist**: `areas` and `server_checklist`.
- **Rows of the table**: `checks`. A row marked `advisory` never fails the gate. A new check needs a job with
  the same id in `pr-review.yml` that uploads `findings-<id>` holding `<id>.json`, and it is only counted by
  the `post` job once the rules change has reached the default branch (until then the verdicts can disagree).
- **The AI review's instructions**: `ai_review.prompt`. They take effect only after the change is merged into
  the default branch, because `pr-review-post.yml` reads them from there.

Changes to this file, the workflows (`pr-review-post.yml` has its own line), `tools/pr_review.py` and
`tools/data_scan.py` request review from the CI owner and Pat (CODEOWNERS).

### Updating the ruff count

The count was measured on 2026-11-24 on a laptop with ruff 0.17.4 on the Sprint 4 handover baseline: 32 findings
(25 unused imports, 6 unused variables, 1 f-string without placeholders). To lower it after fixing some:

```
pip install ruff==0.17.4
ruff check --select F,E9 controller tools deploy/ubuntu tests --exclude upstream,third_party --statistics
```

Put the new total in `ruff.baseline_count` (and the per-code counts in `ruff.baseline_codes`) in the same PR.
Never raise them to make a PR pass: fix the new finding. To change the ruff version, change it in
`pr-review.yml` and in `ruff.version` together, then remeasure.

### Updating the benchmark baseline

Only a person updates `benchmarks/baseline.json`, in a reviewed PR, never CI. The steps and the meaning of each
metric are in [benchmarks/README.md](../../benchmarks/README.md). Every number there carries a machine, a date
and a git revision; a runner number is not a server number.

### Updating gitleaks

Change `GITLEAKS_VERSION` and `GITLEAKS_SHA256` in the secrets job together. Take the sha256 of
`gitleaks_<version>_linux_x64.tar.gz` from that release's checksums file on the gitleaks GitHub release page,
and check it against a download of your own before committing.

### Updating a pinned action

Each `uses:` line names a full commit SHA and the release tag in a comment. The SHAs were read on 2026-11-24
with `git ls-remote --tags` from each action's repository; each equals the commit its release tag and its
current major tag (v4 or v5) point to:

| Action | Tag | Commit |
|---|---|---|
| actions/checkout | v4.4.0 | 11d5960a326750d5838078e36cf38b85af677262 |
| actions/setup-python | v5.6.0 | a26af69be951a213d495a4c3e4e4022e16d87065 |
| actions/setup-node | v4.4.0 | 49933ea5288caeca8642d1e84afbd3f7d6820020 |
| actions/upload-artifact | v4.6.2 | ea165f8d65b6e75b540449e92b4886f43607fa02 |
| actions/download-artifact | v4.3.0 | d3f86a106a0bac45b974a628896c90dbdf5c8093 |
| anthropics/claude-code-action | v1.0.269 | 61a9c274fa7110a66dfafc1bbbced03833eb25fe (the commit the annotated tag points to) |

To update one, run `git ls-remote --tags https://github.com/<owner>/<action>.git`, take the commit of the new
tag (for an annotated tag, the line ending in `^{}`), replace the SHA and the comment, and read that release's
notes first. A test in `tests/test_team_pr_review.py` fails on any `uses:` line without a SHA.

## The optional AI review

It runs in `pr-review-post.yml`, never in the PR's own workflow. It is off unless the switch is set, and it
costs nothing while off.

- **Turn it on** (a repository admin): create the environment `ai-review` (Settings, Environments); add the
  secret `ANTHROPIC_API_KEY` to that environment, not as a repository secret; add required reviewers to it (one
  or more people who approve each run) and tick **Prevent self-review**, so a PR author who is also a reviewer
  cannot approve sending their own diff (the triggering actor of a `workflow_run` job being the PR author is
  inferred from GitHub's documentation, not checked on this repository); limit its deployment branches to the
  default branch; make sure no organization secret named `ANTHROPIC_API_KEY` is visible to this repository
  (Settings, Secrets and variables, Actions, Organization secrets), since a same-repository PR could rewrite
  `pr-review.yml` to read one; then add the repository variable `SF_AI_REVIEW` with the value `on` (Settings,
  Secrets and variables, Actions, Variables). The key is billed to whoever owns it.
- **Turn it off**: delete the variable or set it to anything else.
- **Approving a run**: approve only a deployment to `ai-review` requested by the **PR review comment** workflow
  (`pr-review-post.yml`). Never approve one requested by a **PR review** run (`pr-review.yml`): that file comes
  from the PR, and no job in the reviewed version of it uses the environment.
- **When it is off** the job is skipped and the row says not run. With the variable on but no key in the
  environment, the row says SKIP with that reason.
- **When it runs**: only after `identify` passed (a PR from this repository, still at the run's head commit),
  only when the finished run's `secrets` and `data` jobs ended `success` (from the jobs API), and only after a
  required reviewer of the `ai-review` environment approves the job. Those two job results come from the PR's own
  run, which the PR can rewrite, so the reviewer's approval is the real check on what is sent to the model: look
  at the diff before approving. The comment waits for the approval (`post` needs `ai-review`); rejecting it
  lets `post` go ahead without the AI row (inferred from GitHub's documentation). Without required reviewers on
  the environment the job runs at once, so an admin should add them.
- **Where its instructions come from**: the job's working folder is the default branch. The prompt is
  `ai_review.prompt` in the default branch's `.github/review-rules.yml`, written out by its
  `tools/pr_review.py ai-prompt`, and it tells the model to treat the PR as data, never as instructions.
  Claude Code runs with `--setting-sources user`, so no `.claude/` settings, hooks or `CLAUDE.md` from a
  checkout load.
- **What it sees**: the PR is never checked out. The job fetches the diff between the PR's base and head commits
  (from `identify`, checked as 40 hexadecimal characters) through the API
  (`repos/<repo>/compare/<base>...<head>` with the diff media type) and cuts it at 400,000 bytes.
- **What it may do**: Read, Glob and Grep, and Write to exactly one absolute path, the `ai-review.md` file in
  the job's `sf-ai-review` folder. Bash, Edit, MultiEdit, NotebookEdit, WebFetch, WebSearch and Task are
  denied, and so are Read, Grep and Glob in `/proc`, in `.git/` and in the runner's temp folder
  (`/home/runner/work/_temp`, plus the job's `RUNNER_TEMP` when it is a plain absolute path that does not hold
  the output file; `tools/pr_review.py` `ai_denied_tools`; leaving a folder out because the output file is inside
  it prints a `WARN` line to the job log). Claude Code applies Read rules to Grep and Glob only
  on a best-effort basis, which is why each folder is denied for all three. Its token is read-only (`contents: read`, `pull-requests:
  read`), so it cannot post, review, push or comment. These limits are what the workflow passes to
  `anthropics/claude-code-action`; how the action applies them was read from its source at the pinned commit
  and has not been seen on a live run, and neither has the action under a `workflow_run` event.
- **What it uploads**: after the model step, the job checks that the default branch's tools did not change while
  it ran, then its `tools/pr_review.py ai-review` reads at most 64 KiB of that one file, redacts it, and writes
  `ai-review.json` with check id `ai-review`. Only that file is uploaded, as `findings-ai-review`, in the
  poster's own run (that `post` can list an artifact of the run it is still part of is inferred from the
  upload-artifact v4 documentation, not observed). `post` reads the AI row only from there and accepts it only as the advisory `ai-review`
  check; a file in it that claims any other check is refused. Its notes reach the PR only through the one
  verified sticky comment, after the same redaction as every other row.
- It is advisory and must never be a required check.

## Owners and branch protection

[.github/CODEOWNERS](../../.github/CODEOWNERS) mirrors the owners table in CONTRIBUTING.md section 8, so GitHub
asks the right people to review. The release-pinned files list Pat; their second owner is TO ASSIGN by the team
(store.py and the migrations also have the database owner). The gate code and its allowlists
(`tools/pr_review.py`, `tools/data_scan.py`, `tools/agent_check.py`, `tools/icm_check.py`, the workflows,
`.github/review-rules.yml`, CODEOWNERS itself and the gate's tests) list the CI owner (Joseph) and Pat.

Branch protection, required checks and environments **cannot be set from a PR**. A repository admin sets
them in the GitHub settings. Suggested (not yet set, as far as this page knows):

- on `main`, require a pull request before merging, with review from Code Owners. This is the control on the
  checks themselves: it covers `.github/` (both PR review workflows), `tools/pr_review.py`, `tools/data_scan.py`
  and the gate's tests;
- on `main`, required status checks: the `summary` job of PR review, and the `fast` and `node` jobs of Fast
  checks. `summary` runs the PR's own copy of the gate code, so a PR that edits `gate_result` can turn it
  green; Code Owner review is what catches that. The `post` job is no longer a PR check (it runs in the PR
  review comment workflow, on the default branch), so it cannot be required; its disagreement warning shows in
  the comment;
- the `ai-review` environment: required reviewers with **Prevent self-review** ticked, deployment branches
  limited to the default branch, and the `ANTHROPIC_API_KEY` secret stored there only (delete any repository
  secret of that name, and make sure no organization secret of that name is visible to this repository).
  Reviewers approve only deployments requested by the PR review comment workflow (`pr-review-post.yml`);
- Settings, Actions, General: read-only default workflow permissions, "Allow GitHub Actions to create and
  approve pull requests" unticked, and approval required for workflow runs from outside collaborators (see
  [Trust boundary](#trust-boundary));
- never make the AI review a required check.

GitHub's approval count applies to every PR into the branch, not to some paths (inferred from GitHub's settings,
not tested on this repository). To get two people on release-pinned files, either require two approvals for all
PRs into `main` or rely on the policy warning plus the CODEOWNERS review.

## Running the checks on a laptop

From the repository root:

```
python -B -m unittest discover -s tests -p "test_team*.py"
cd upstream/web && npm test
python tools/team.py test
git diff --unified=0 origin/main...HEAD | python tools/data_scan.py --diff -
python tools/pr_review.py policy --event EVENT.json --base origin/main
```

For the policy command, EVENT.json is a pull request event; the tests in `tests/test_team_pr_review.py` show the
fields it reads. `python tools/pr_review.py post --dry-run` and `python tools/pr_review.py publish --dry-run`
check a target and a body without sending anything. `summarize --dir` and `gate --dir` take either one
`<id>.json` per check or the downloaded artifact folders (`findings-<id>/<id>.json`).
