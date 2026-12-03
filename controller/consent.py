"""Versioned prototype notice and two-step session consent validation."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path

DOCUMENT = {
    "version": "prototype-sam-v4-2026-11-05",
    "title": "Oral exam recording and privacy information",
    "text": """Prototype notice - for invented test answers only

What happens
The examiner asks questions aloud. Your microphone captures speech only during your turn: while you hold the answer button or, in an exam your professor has set to hands-free, from when the examiner stops speaking until your answer is sent. It is off while the examiner speaks. You can type an answer instead.

What is saved
Spoken answers are processed locally into text. Submitted spoken answers are retained as audio alongside their transcripts for professor playback (in a hands-free exam, an answer you ask to redo is kept too, marked as redone); no student video is captured or saved. Your entered first name, last name, nine-digit JAC card number, answer text, the examiner's questions, and consent record are saved for professor review. These entered details do not verify your identity. Use invented names and numbers for this prototype test. Each submitted spoken answer has a playback control in professor session review. Typed answers have no recording.

AI and grading
Local models transcribe speech and select or write follow-up questions. After the exam, the professor can ask the local model to compare your transcript with expected answer points and suggest a level of attainment. Transcripts and suggestions can contain mistakes. The professor reviews your answers and makes the final grading decision; suggestions and routing labels are not final grades.

Access and storage
Session text, submitted answer recordings, and consent acknowledgements stay in this local installation. Ubuntu uses its persistent data folder; Windows stores recordings separately from the source checkout. Anyone with access to this prototype's professor interface or its files may be able to read them. University sign-in and record access controls are not implemented. Do not enter real student records or confidential information.

Retention
This prototype has no approved retention schedule or automatic deletion policy. Test records remain until the operator deletes their session. Deleting a session removes its answer recordings, transcript, and notes from this installation; exported copies or backups must be handled separately. Real student use requires approved storage, access, retention, and consent arrangements first.

Your choice
If you do not agree, go back or close the page. No exam starts and no answer audio is captured before you confirm. During the exam you can choose End session; answers already submitted, including their recordings, remain in the saved test session until it is deleted.

Questions
Ask the professor or project operator about this test before proceeding. This notice is a development draft, not university-approved consent or a claim of FERPA compliance.

Two steps
First, review this information and agree to saving your test answer recordings and transcripts. Second, confirm that you want to start the exam and allow microphone capture during your turns, as described above.
""",
}

_config = Path(os.environ.get("SF_CONSENT_CONFIG") or Path(__file__).resolve().parents[1] / "config" / "consent.sample.json")
if _config.is_file():
    DOCUMENT.update(json.loads(_config.read_text(encoding="utf-8")))
DOCUMENT["sha256"] = hashlib.sha256(DOCUMENT["text"].encode("utf-8")).hexdigest()


def validate_consent(value):
    if not isinstance(value, dict):
        raise ValueError("Review the privacy information and confirm exam startup first.")
    if value.get("document_version") != DOCUMENT["version"]:
        raise ValueError("The privacy information has changed. Review the current version before starting.")
    if value.get("information_accepted") is not True or value.get("start_confirmed") is not True:
        raise ValueError("Both consent steps must be accepted before starting.")
    typed_name = str(value.get("typed_name") or "").strip()
    if len(typed_name) < 2 or len(typed_name) > 120 or value.get("age_attested") is not True:
        raise ValueError("Type your full name and confirm that you are 18 or older before signing.")
    reviewed_at = value.get("information_accepted_at")
    try:
        reviewed = datetime.fromisoformat(reviewed_at.replace("Z", "+00:00"))
        if reviewed.tzinfo is None:
            raise ValueError()
    except (AttributeError, TypeError, ValueError):
        raise ValueError("The information acceptance time is missing or invalid.") from None
    return {
        "document_version": DOCUMENT["version"],
        "document_title": DOCUMENT["title"],
        "document_text": DOCUMENT["text"],
        "document_sha256": DOCUMENT["sha256"],
        "typed_name": typed_name,
        "age_attested": True,
        "identity_method": "entered_details_only",
        "information_accepted": True,
        "information_accepted_at_client": reviewed_at,
        "start_confirmed": True,
        "confirmed_at": datetime.now(timezone.utc).isoformat(),
        "text_logging": True,
        "audio_saved": True,
        "video_saved": False,
    }
