"""Nothing on screen reads like a grade. The professor does all grading, outside SprintForge; the examiner never
judges an answer. This reads the template of every Vue file of the SprintForge pages and fails for a line that
says "grade" or "score" unless the same line makes clear who grades (or that nothing is graded).

The examiner's fixed spoken lines get the same check (sprint 4 package F2): the transitions, the fixed redirect,
skip, rephrase and redo pieces, the fallbacks, every *_LINE constant in interview.py and the opening and closing of
every bank in config/question-banks. None may hold a judging word (interview.JUDGMENT) unless the line also makes
clear who grades, an em or en dash, or a sentence over 25 words. A failing line is allowlisted below with a reason
rather than reworded here, because new wording needs its pre-rendered clip rendered again on the GPU."""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = ROOT / "upstream" / "web" / "src" / "sprintforge"
BANKS = ROOT / "config" / "question-banks"
LONGEST_SENTENCE = 25   # words; FOLLOW_UP_SYSTEM asks the model for the same
# spoken lines that fail the check for a reason it cannot see: {line: reason}. Empty on 2026-11-24 (every line passed).
SPOKEN_ALLOWED: dict[str, str] = {}
WORD = re.compile(r"\b(grade|score)", re.IGNORECASE)
# a line may use the word when it also says one of these (compared in lower case)
MAKES_IT_CLEAR = ("never", "not a grade", "professor", "outside sprintforge", "you do all grading", "no grade")
# exact lines (stripped) that are fine for a reason the phrases above do not show; keep this list short
ALLOWED_LINES: set[str] = {
    # the last line of the Class progress card (SessionsTab.vue): it says outright that the counts are no grade
    """<p class="sf-muted small">Counts only. Nothing here is a grade.</p>""",
    # how well a section of course material matched the drafting settings: about a document, not a student
    "These sections scored well under your settings but got no usable question from the model. Draft again, or write",
    # "gradebook" is the name of the Canvas export a class list can be made from
    """<p class="sf-muted small">Columns: first_name, last_name, jac_number, and optionally preferred_name. A Canvas gradebook export works too. {{ BOX ? 'Saved on the class server. The SprintForge team can read it.' : 'Saved only on this laptop.' }}</p>""",
}


def template_lines(text: str) -> list[tuple[int, str]]:
    """(line number, line) for every line of the file's outer <template> block."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip().startswith("<template")), None)
    end = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].strip() == "</template>"), None)
    if start is None or end is None:
        return []
    return [(i + 1, lines[i]) for i in range(start, end + 1)]


def offending(text: str) -> list[tuple[int, str]]:
    found = []
    for number, line in template_lines(text):
        low = line.lower()
        if WORD.search(line) and not any(phrase in low for phrase in MAKES_IT_CLEAR) and line.strip() not in ALLOWED_LINES:
            found.append((number, line.strip()))
    return found


def spoken_lines() -> list[tuple[str, str]]:
    """(where, line) for every fixed line the examiner says."""
    import interview
    lines = [("TRANSITIONS", line) for line in interview.TRANSITIONS]
    lines += [("FIXED_LINES", line) for line in interview.FIXED_LINES]
    lines += [(name, getattr(interview, name)) for name in ("FOLLOW_UP_FALLBACK", "CLOSING_FALLBACK", "BOARD_OPENING")]
    lines += [(name, value) for name, value in sorted(vars(interview).items()) if name.endswith("_LINE") and isinstance(value, str)]
    for path in sorted(BANKS.glob("*.json")):
        bank = json.loads(path.read_text(encoding="utf-8"))
        lines += [(f"{path.name}:{key}", bank[key]) for key in ("opening", "closing") if str(bank.get(key) or "").strip()]
    return lines


def spoken_problems(where: str, line: str) -> list[str]:
    import interview
    if line in SPOKEN_ALLOWED:
        return []
    found = []
    low = line.lower()
    words = [match.group(0) for match in interview.JUDGMENT.finditer(line)]
    if words and not any(phrase in low for phrase in MAKES_IT_CLEAR):
        found.append(f"{where}: judging word {words}: {line[:160]}")
    if "\u2014" in line or "\u2013" in line:
        found.append(f"{where}: em or en dash: {line[:160]}")
    found += [f"{where}: sentence over {LONGEST_SENTENCE} words: {sentence[:160]}"
              for sentence in re.split(r"(?<=[.!?])\s+", line) if len(sentence.split()) > LONGEST_SENTENCE]
    return found


class NoGradeWordsTests(unittest.TestCase):
    def test_the_check_itself(self):
        page = "<!-- grade in a comment above the template is not on screen -->\n<template>\n  <p>Your score is 4.</p>\n" \
               "  <p>Not a grade: a suggestion.</p>\n  <p>The professor grades.</p>\n  <p>Upgrade later.</p>\n</template>\n<script setup>\nconst grade = 1\n</script>\n"
        self.assertEqual(offending(page), [(3, "<p>Your score is 4.</p>")])

    def test_no_page_reads_like_a_grade(self):
        files = sorted(PAGES.glob("*.vue"))
        self.assertGreater(len(files), 10)
        problems = [f"{path.name}:{number}: {line[:160]}" for path in files
                    for number, line in offending(path.read_text(encoding="utf-8"))]
        self.assertEqual(problems, [], "\n" + "\n".join(problems))

    def test_the_spoken_check_itself(self):
        self.assertTrue(spoken_problems("x", "Great job. Next question."))
        self.assertTrue(spoken_problems("x", "Thanks \u2014 next question."))
        self.assertTrue(spoken_problems("x", " ".join(["word"] * 26) + "."))
        self.assertEqual(spoken_problems("x", "Your professor will review your answers. Nothing here is a grade."), [])
        self.assertEqual(spoken_problems("x", "Thanks. Next question."), [])

    def test_no_fixed_spoken_line_judges_or_runs_on(self):
        lines = spoken_lines()
        self.assertGreater(len(lines), 20)
        problems = [problem for where, line in lines for problem in spoken_problems(where, line)]
        self.assertEqual(problems, [], "\n" + "\n".join(problems))
        self.assertTrue(set(SPOKEN_ALLOWED) <= {line for _, line in lines}, "an allowlisted line is no longer spoken")


if __name__ == "__main__":
    unittest.main()
