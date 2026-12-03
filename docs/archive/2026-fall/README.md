# Archive: fall 2026 (history)

Updated 2026-11-24.

Dated guides that used to sit in the repository's entry files. They are kept so the record of what the team did and said is not lost. Nothing in this folder is a current procedure. Do not follow a command from here without checking the current docs first.

| File | What it was | Replaced by |
|---|---|---|
| [AGENTS-2026-10-26.md](AGENTS-2026-10-26.md) | The "State recorded 2026-10-26" section of `AGENTS.md`: the 26 October USB box-day release, the box history from 19 to 22 October and the teammate procedure for that day | [AGENTS.md](../../../AGENTS.md) "Current state" and "Where things are" |
| [START-HERE-2026-10-26.md](START-HERE-2026-10-26.md) | The old `START-HERE.md`: box update and Windows teammate setup for 26 October, moved here with `git mv` | [START-HERE.md](../../../START-HERE.md), which points to the handbook's getting-started page and [CONTRIBUTING.md](../../../CONTRIBUTING.md) |

How the move was done (2026-11-24, Sprint 4 handover work):

- The text is unchanged. Only relative link paths were rewritten so they still resolve from this folder.
- These files describe earlier class review procedures. The contributor workflow is in [CONTRIBUTING.md](../../../CONTRIBUTING.md) section 1.
- The USB stick procedure they describe is now the fresh install and offline recovery path, not how a release reaches the class server. The deploy path is in the handbook's deployment guide (`docs/handbook/deployment.md`).
- Other dated files still live in `docs/team/` (the 2026-10-26 box update guide, its review, the assistant prompt and the 2026-10-20 USB update). [docs/CONTEXT.md](../../CONTEXT.md) lists them as dated or historical.

`tools/agent_check.py` (rule R1) skips this folder when it looks for superseded branch names, so history can quote them.
