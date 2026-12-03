# config/ routing

Settings and sample data the app reads at start. This file is not on any allowlist line, so it never
ships. The rules for what ships are in [export_allowlist.txt](../deploy/ubuntu/export_allowlist.txt).

## What ships and what does not

| File or folder | Ships to the box? | Notes |
|---|---|---|
| `avatars.json`, `backgrounds.json`, `courses.json`, `models.json` | Yes (allowlist lines 32-36) | |
| `*.box.json` (`models.box.json`, `sources.box.json`) | Yes (line 37) | box-like profile overrides |
| `*.sample.json` (`consent.sample.json`) | Yes (line 38) | |
| `backgrounds/**` | Yes (line 34) | exam backgrounds, large images |
| `question-banks/sample-oral-exam.json`, `question-banks/sample-interview.json` | Yes (lines 40-41) | the two shipped samples |
| `avatars/duke-dog*`, `avatars/shadow.svg`, `avatars/prof_duke*` | Yes (lines 42-46) | |
| `sources.json` | **No**, private and denied | built-in deny list, allowlist header lines 7-8 |
| other `question-banks/*.json`, `retrieval-*.json`, `sources-cpu.json`, `sample-class-list.csv` | No | not matched by any include line |

Adding a file here does not make it ship. Changing what ships means editing the allowlist, which is a
release change: say so in the PR.

## Question banks

- `question-banks/sample-oral-exam.json` and `sample-interview.json` are the shipped samples. On the
  box they seed the data folder once; a professor's saved banks are never overwritten
  (see the docstring at the top of `controller/sf_paths.py`).
- Other bank files in this folder are local test or course drafts. Use invented content only.

## models.json vs models.box.json

- `models.json` is the model registry used everywhere (CONTRACT.md section 5).
- `models.box.json` is a small override applied on box-like profiles (`box` and `laptop8g`), as
  described in [CONTRACT.md](../deploy/ubuntu/CONTRACT.md) sections 5 and 10e.
- Do not copy model URLs or ports into other docs; link CONTRACT.md instead.

## Student data

`sample-class-list.csv` holds invented data only. Never add a real class list, real names or real
student IDs anywhere in `config/`. Real rosters stay on the server.
