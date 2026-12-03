"""The documents a grader or the next team opens must agree with the repository. The documents are the ones
written or corrected on 2026-11-11 (DOCS), the entry files and benchmark guide added in the Sprint 4 handover on
2026-11-24 (HANDOVER_DOCS) and every page under docs/handbook/ and docs/handbook/how-to/ (HANDBOOK). For each, this
fails when the text holds an em dash or an en dash (the team writes without them), and when a path set in backticks
does not exist in the repository (NOT_IN_THIS_REPOSITORY lists the few that are named on purpose). It cannot check
that a sentence is true; it catches the cheap, common way a document goes stale: it names a file that moved or
never existed. Metric keys and other dotted names that are not paths belong in bold or plain text, not backticks."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# documents created (first six) or corrected (the next six) on 2026-11-11; their absence marks an export
DOCS = (
    "docs/sprint3-goal-evidence.md",
    "docs/grading-and-analytics.md",
    "docs/demo-script-sprint3.md",
    "docs/accessibility.md",
    "docs/avatar-spike.md",
    "docs/handover-plan.md",
    "THIRD-PARTY-NOTICES.md",
    "AGENTS.md",
    "README.md",
    "docs/team/STATUS.md",
    "docs/professor-accounts.md",
    "docs/consent.md",
)
# the entry files and the benchmark guide, added in the Sprint 4 handover (2026-11-24). A missing one fails
# test_every_listed_document_is_in_the_tree by name instead of skipping the whole check.
HANDOVER_DOCS = (
    "START-HERE.md",
    "CONTRIBUTING.md",
    "CLAUDE.md",
    "benchmarks/README.md",
)
# every handbook page and how-to guide, found by name so a new page is covered without editing this list
HANDBOOK = tuple(sorted(path.relative_to(ROOT).as_posix()
                        for folder in ("docs/handbook", "docs/handbook/how-to")
                        for path in (ROOT / folder).glob("*.md")))
DASHES = (chr(0x2014), chr(0x2013))  # em dash, en dash
BACKTICKED = re.compile(r"`([^`\s]+)`")
HAS_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,6}$")
# backticked text that looks like a repository path and is not one; keep this short and say why
NOT_IN_THIS_REPOSITORY = {
    "./start.sh": "a command typed in ~/project on the class server (README.md)",
    "./stop.sh": "a command typed in ~/project on the class server (README.md)",
    "setup/manifest.json": "a file on the SPRINTFORGE USB stick (the USB skill and the archived 2026-10-26 procedure)",
    "Systran/faster-whisper-base.en": "the name of a Hugging Face repository (THIRD-PARTY-NOTICES.md)",
    # named because it is missing: `sprintforge bench` (controller/sfctl.py) runs it and it does not exist yet
    "deploy/ubuntu/bench_client.py": "a missing file, the known issue at the end of benchmarks/README.md",
}


def repo_paths(text: str) -> list[tuple[int, str]]:
    """(line number, path) for every backticked repository-relative path with a slash and a file extension."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        for token in BACKTICKED.findall(line):
            if "/" not in token or not HAS_EXTENSION.search(token):
                continue
            if token.startswith(("http", "~")) or re.match(r"^[A-Za-z]:", token) or any(c in token for c in "*<>$%{"):
                continue  # a web address, a path on a server or a laptop, or a pattern
            found.append((number, token))
    return found


class DocsTruthTests(unittest.TestCase):
    def test_the_check_itself(self):
        text = ("See `controller/edge.py` and `no/such/file.py`.\n"
                "Open `https://192.0.2.254:8600/index.html`, `~/project/start.sh`, `C:/Users/someone/notes.md`.\n"
                "A folder `controller/tests/`, a word `README.md`, a pattern `db/migrations/*.sql`, a command `cd docs/x.md now`.\n")
        self.assertEqual(repo_paths(text), [(1, "controller/edge.py"), (1, "no/such/file.py")])

    def documents(self):
        # an export leaves the 2026-11-11 documents out; that is the only case that skips
        if not all((ROOT / name).is_file() for name in DOCS):
            self.skipTest("the documents are not in this tree (an export)")
        return DOCS + tuple(name for name in HANDOVER_DOCS if (ROOT / name).is_file()) + HANDBOOK

    def test_every_listed_document_is_in_the_tree(self):
        self.documents()
        missing = [name for name in HANDOVER_DOCS if not (ROOT / name).is_file()]
        self.assertEqual(missing, [], "listed in HANDOVER_DOCS but not in the repository (renamed or not merged)")

    def test_no_em_or_en_dashes(self):
        problems = []
        for name in self.documents():
            for number, line in enumerate((ROOT / name).read_text(encoding="utf-8").splitlines(), 1):
                if any(dash in line for dash in DASHES):
                    problems.append(f"{name}:{number}: {line.strip()[:100]}")
        self.assertEqual(problems, [], "\n" + "\n".join(problems))

    def test_every_backticked_path_exists(self):
        problems, checked = [], 0
        for name in self.documents():
            for number, path in repo_paths((ROOT / name).read_text(encoding="utf-8")):
                if path in NOT_IN_THIS_REPOSITORY:
                    continue
                checked += 1
                if not (ROOT / path).exists():
                    problems.append(f"{name}:{number}: `{path}` is not in the repository")
        self.assertEqual(problems, [], "\n" + "\n".join(problems))
        self.assertGreater(checked, 60)  # the documents really do point at files

    def test_the_demo_script_tells_the_presenter_what_a_hands_free_exam_really_shows(self):
        """The demo runs hands-free. There the waiting sentence ("Still working. ...") is read out to screen readers
        only; a sighted presenter sees moving dots beside "Microphone off" and the label "Thinking". The trouble
        table must point at those, and everything it quotes from the screen must be in the pages."""
        self.documents()
        script = (ROOT / "docs/demo-script-sprint3.md").read_text(encoding="utf-8")
        table = script.split("## If something goes wrong on stage")[1].split("## ")[0]
        silent = next(line for line in table.splitlines() if line.startswith("| The examiner is silent"))
        self.assertNotIn("Read the status line", silent)
        self.assertNotIn("Still working", silent)
        pages = ROOT / "upstream" / "web" / "src" / "sprintforge"
        student = (pages / "StudentView.vue").read_text(encoding="utf-8")
        for shown in ("Microphone off", "Thinking"):
            self.assertIn(f'"{shown}"', silent)
            self.assertIn(f"'{shown}'", student)
        # the sentence is still there for screen readers, in the hands-free layout
        self.assertIn('<p class="sf-sr" aria-live="assertive">{{ statusText }}</p>', student)
        sources = "".join(path.read_text(encoding="utf-8") for path in sorted(pages.glob("*"))
                          if path.suffix in (".vue", ".js") and not path.name.endswith(".test.js"))
        for quoted in re.findall(r'"([^"]+)"', table):
            self.assertIn(quoted, sources, f"the trouble table quotes {quoted!r}, which no page shows")


if __name__ == "__main__":
    unittest.main()
