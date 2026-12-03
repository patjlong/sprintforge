"""Which bank questions a student can be asked.

A new exam's bank starts with one placeholder question (interview.new_bank) so the editor has something to show.
That placeholder, a blank question and a hidden question are never asked, never counted as a question of the exam
and never dealt as an index card. The professor's bank editor still lists every question.

Used by interview.py (setup count, picking questions, the sentences prepared ahead of an exam) and catalog.py
(the question count beside each exam). No imports, so both can import it without a cycle.
"""

PLACEHOLDER_TEXT = "Replace this with your first question."


def usable(q: dict) -> bool:
    """True for a question the examiner may ask: not hidden, not blank, not the new-exam placeholder."""
    return not q.get("hidden") and str(q.get("text", "")).strip() not in ("", PLACEHOLDER_TEXT)
