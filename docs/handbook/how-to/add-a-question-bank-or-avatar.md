# How to add a question bank or an avatar

Owner: TO ASSIGN

Written 2026-11-24 from the source. Professors normally do both in the browser (Question banks and Avatars tabs).
This page is for the team: adding a bank or avatar that ships with the app, and knowing what happens behind the tabs.

## Question banks

A bank is one JSON file: `id`, `title`, `mode` (`oral_exam`, `interview` or index cards), `opening`, `closing`,
`follow_up_policy`, `max_follow_ups` and a list of `questions`. Each question has an `id`, a `topic`, the `text`, and
either a written `follow_up` or `probe_hints` that guide a model-written follow-up. Copy the shape of
`config/question-banks/sample-oral-exam.json`.

Where banks live (from source: the docstring of `controller/sf_paths.py` and [config/CONTEXT.md](../../../config/CONTEXT.md)):

- On the server, the professors' banks live in the data folder (`SF_DATA_DIR`, `banks/`). The two shipped samples,
  `config/question-banks/sample-oral-exam.json` and `config/question-banks/sample-interview.json`, seed that folder
  once and are never copied over a professor's saved bank.
- Other files in `config/question-banks/` are local test or demo banks and **do not ship**: only the two samples are
  on the export allowlist (`deploy/ubuntu/export_allowlist.txt`).

To add a bank for everyone, the simplest path is to create it in the Question banks tab on the server (it belongs
to the signed-in professor). To ship a new sample with the app, add the file, add an include line to the export
allowlist (a release change; say so in the PR), and run the export and scrub tests in `deploy/ubuntu/tests/`.

Rules for bank content:

- Invented, course-appropriate content only.
- Every question's text and written follow-up becomes a pre-rendered clip; a bank whose lines have no clips plays
  them live. See [change-what-the-examiner-says.md](change-what-the-examiner-says.md).
- The exam's settings decide the follow-up policy for a live session; the bank's own `follow_up_policy` is used by
  the demo fixtures. Which should win is an open product decision ([known-issues.md](../known-issues.md)).

Tests: `controller/test_followup_policy.py` and `controller/test_followup_settings.py` cover the follow-up rules;
`controller/test_placeholder_question.py` covers questions that are hidden or blank;
`controller/tests/test_demo_exams.py` loads the demo banks.

## Avatars

Avatars are listed in `config/avatars.json`. Each entry has an `id`, a `name`, a `render` kind, an image, a Kokoro
`voice` with `speed` and `pitch`, and a `status`. The render kinds (from source, `controller/catalog.py`):

| Render | What it is | Built by |
|---|---|---|
| `static` | a still picture | nothing to build |
| `puppet` | a cut-out jaw that moves with the voice | `controller/make_puppet_avatar.py` |
| `pixel` | pixel art with preset moves | `controller/make_pixel_avatar.py` |
| `sprite` | a sprite sheet | `controller/make_sprite_avatar.py` |
| `lipsync` | the real talking head (Professor Duke, `prof_duke`); on the class server it runs as the MuseTalk-prepared `prof_duke_mt` | prepared on a GPU; `controller/make_idle_avatar.py` builds the idle loop |

When a professor uploads a photo in the Avatars tab, `Catalog.build_avatar` in `controller/catalog.py` runs the
matching builder as a separate process with the backend's Python. On the class server a new avatar can only be a
`sprite` or `pixel` one (`Catalog`, the `LIPSYNC_OFF` refusal under `sf_paths.box_like`); only the prepared
Professor Duke talks with lip sync there.

To ship a new preset avatar: add its entry to `config/avatars.json`, put its image under `config/avatars/`, and add an
include line to the export allowlist if the file pattern is not already covered (today it ships
`config/avatars/duke-dog.jpg`, `config/avatars/shadow.svg`, the `duke-dog-pixel` folder and the `prof_duke*`
files). A new lip-sync avatar also
needs a prepared avatar folder on the server and its own clip renders, which only a GPU machine can make.

Tests: `controller/tests/test_catalog_persona_box.py` (personas on the box profile) and the catalog tests in
`controller/` (`python -B -m unittest discover -s controller -p "test_*.py"`).

## Warnings

- Changing the export allowlist is a release change.
- Images must be your own or properly licensed; record third-party sources in
  [THIRD-PARTY-NOTICES.md](../../../THIRD-PARTY-NOTICES.md). No real person's likeness without written permission.
- Never use a real class list or real student names in a sample bank.

## PR checklist

- [ ] Bank JSON validated by the tests; invented content only.
- [ ] Export allowlist changed only if the file must ship, and the PR says so.
- [ ] Clips rendered for new fixed lines, or the PR says they will play live.
- [ ] Avatar image licensed and noted; voice, speed and pitch chosen and heard.
- [ ] Both controller suites pass.
