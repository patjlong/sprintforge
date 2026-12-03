"""HTTP routes for an exam's course materials, called from gateway.py.

GET  /catalog/materials/markdown?course=&exam=&name=   one file's Markdown (View Markdown panel)
GET  /catalog/materials/draft-settings?course=&exam=   saved drafting settings, their options, the files
GET  /catalog/materials/drafts?course=&exam=           drafts waiting for review, and the last run's topics
POST /catalog/materials/reconvert        {course, exam, name?}          convert one file again (all when name is empty)
POST /catalog/materials/draft-settings   {course, exam, settings}       save drafting settings
POST /catalog/materials/draft            {course, exam, settings?}      draft questions (never adds them to the bank)
POST /catalog/materials/draft/decide     {course, exam, id, action, edits?}  accept (adds to the bank) or reject
POST /catalog/materials/fill-board       {course, exam}                 Index cards: draft questions for the empty cards
POST /catalog/materials/draft/accept-all {course, exam}                 accept every waiting draft (up to the bank's limit)

Logic lives in materials_md.py (conversion) and question_drafts.py (drafting); this file only wires them to
the gateway's catalog, interview engine, model route and session log.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import materials_md
import question_drafts

BOARD_SIZE = 25  # interview.BOARD_SIZE: cards on the Index cards table


def _exam(gateway: Any, course: str, exam: str) -> tuple[Path, list[dict[str, Any]], dict[str, Any]]:
    catalog = gateway.catalog
    _, exam_row = catalog.find_exam(course, exam)  # raises ValueError for an unknown course or exam
    return catalog._material_folder(course, exam), catalog.materials(course, exam), exam_row


def _files(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"name": row["name"], "kind": row.get("kind"), "markdown": row.get("markdown") or {}} for row in rows if row.get("name")]


def get(gateway: Any, path: str, query: dict[str, str]) -> dict[str, Any]:
    course, exam = query.get("course", ""), query.get("exam", "")
    if path == "/catalog/materials/markdown":
        folder, rows, _ = _exam(gateway, course, exam)
        row = next((r for r in rows if r.get("name") == query.get("name", "")), None)
        if row is None:
            raise FileNotFoundError(query.get("name", ""))
        return materials_md.read_markdown(folder, row)
    if path == "/catalog/materials/draft-settings":
        folder, rows, _ = _exam(gateway, course, exam)
        return {"settings": question_drafts.load_settings(folder), "options": question_drafts.options(), "files": _files(rows),
                "pdf_converter": materials_md.pdf_available()}
    if path == "/catalog/materials/drafts":
        folder, _, _ = _exam(gateway, course, exam)
        return question_drafts.pending(folder)
    raise FileNotFoundError(path)


def post(gateway: Any, path: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    course, exam = str(payload.get("course", "")), str(payload.get("exam", ""))
    if path == "/catalog/materials/reconvert":
        folder, rows, _ = _exam(gateway, course, exam)
        with gateway.catalog.lock:
            rows = materials_md.reconvert(folder, rows, str(payload.get("name") or "") or None)
        gateway.session.event("material_reconverted", {"course": course, "exam": exam, "files": len(rows)})
        return {"materials": rows}
    if path == "/catalog/materials/draft-settings":
        folder, _, _ = _exam(gateway, course, exam)
        return {"settings": question_drafts.save_settings(folder, payload.get("settings") or {})}
    if path == "/catalog/materials/draft":
        folder, rows, exam_row = _exam(gateway, course, exam)
        settings = payload.get("settings")
        settings = question_drafts.save_settings(folder, settings) if isinstance(settings, dict) else question_drafts.load_settings(folder)
        bank = gateway.interview.bank(exam_row["bank_id"])
        return question_drafts.run_draft(folder, rows, settings, bank.get("questions", []), gateway.route, gateway.session.event,
                                         model=getattr(gateway, "model", None),  # the gateway's live model tag (config/models.json)
                                         style=question_drafts.style_profile(bank.get("questions", [])))  # read like the professor's own
    if path == "/catalog/materials/fill-board":
        # Index cards: the table holds 25 cards, one per visible question. Draft the missing ones from this exam's
        # materials, leaning toward the topics the professor's own questions already cover. Like any draft, nothing
        # reaches the bank (or a student) until the professor accepts it.
        folder, rows, exam_row = _exam(gateway, course, exam)
        questions = gateway.interview.bank(exam_row["bank_id"]).get("questions", [])
        visible = [q for q in questions if not q.get("hidden") and not question_drafts.is_placeholder(q)]
        missing = BOARD_SIZE - len(visible)
        if missing <= 0:
            return {"ok": True, "missing": 0, "drafts": [], "message": "The table is already full: 25 questions are visible."}
        settings = question_drafts.load_settings(folder)
        topics = []
        for question in visible:
            topic = str(question.get("topic", "")).strip()
            if topic and topic.lower() not in {t.lower() for t in topics}:
                topics.append(topic)
        settings = {**settings, "count": min(missing, question_drafts.MAX_COUNT), "skip_duplicates": True,
                    "focus": (topics + [t for t in settings["focus"] if t.lower() not in {x.lower() for x in topics}])[:20]}
        # written to read like the professor's own questions (their examples, length, phrasing and openings)
        style = question_drafts.style_profile(questions)
        result = question_drafts.run_draft(folder, rows, settings, questions, gateway.route, gateway.session.event,
                                           model=getattr(gateway, "model", None), style=style)
        result["missing"] = missing
        result["style_examples"] = len(style["examples"]) if style else 0
        if missing > question_drafts.MAX_COUNT and result.get("written"):
            result["message"] += f" At most {question_drafts.MAX_COUNT} are drafted at a time; draft again for the rest."
        gateway.session.event("board_fill_drafted", {"course": course, "exam": exam, "missing": missing,
                                                     "written": result.get("written", 0)})
        return result
    if path == "/catalog/materials/draft/accept-all":
        folder, _, exam_row = _exam(gateway, course, exam)
        engine = gateway.interview
        accepted, errors, bank = 0, [], None
        for draft in question_drafts.pending(folder)["drafts"]:
            try:
                result = question_drafts.decide(folder, draft["id"], "accept", None, lambda: engine.bank(exam_row["bank_id"]),
                                                engine.save_bank)
            except ValueError as exc:  # a draft without a usable question is skipped; a full bank stops the run
                errors.append(str(exc))
                if "most it can hold" in str(exc):
                    break
                continue
            accepted, bank = accepted + 1, result["bank"]
        gateway.session.event("material_drafts_accepted_all", {"course": course, "exam": exam, "accepted": accepted})
        if bank is not None and hasattr(gateway, "prewarm_bank"):
            gateway.prewarm_bank()
        return {"accepted": accepted, "bank": bank or engine.bank(exam_row["bank_id"]), "message": errors[0] if errors else ""}
    if path == "/catalog/materials/draft/decide":
        folder, _, exam_row = _exam(gateway, course, exam)
        engine = gateway.interview
        result = question_drafts.decide(folder, str(payload.get("id", "")), str(payload.get("action", "")), payload.get("edits"),
                                        lambda: engine.bank(exam_row["bank_id"]), engine.save_bank)
        gateway.session.event("material_draft_decided", {"course": course, "exam": exam, "action": payload.get("action"),
                                                         "edited": bool(result["draft"].get("edited"))})
        if "bank" in result and hasattr(gateway, "prewarm_bank"):
            gateway.prewarm_bank()  # the bank changed: get the new line's voice ready
        return result
    return None
