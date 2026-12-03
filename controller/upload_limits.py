"""The size limit of every file upload, in one table (2026-11-11). Stdlib only.

A professor uploads files in five places. Each has a limit, and the sentence a too-large file is answered with:

    upload                  route (under /gw on the page)        limit    checked by the gateway in
    class list (CSV)        /catalog/roster/upload                5 MB    identity.ClassLists.import_csv
    question list           /catalog/question-list/upload        20 MB    question_list.parse
    course material         /catalog/materials/upload            60 MB    catalog.Catalog.store_material
    exam background         /catalog/background/upload           20 MB    gateway.Handler.do_POST, catalog.create_background
    avatar photo, voice     /catalog/avatar/upload?part=...   15, 25 MB   catalog.Catalog.store_avatar_file

Before this table the three layers disagreed: the page had no limit, the edge let 100 MB through for every route,
and only the gateway knew the real number, after the whole file had travelled. Now:

  * the page checks the file's size before it sends anything (upstream/web/src/sprintforge/uploads.js, the same
    numbers and sentences; controller/tests/test_upload_limits.py compares the two tables);
  * the edge refuses a larger body for that route with 413 and the same sentence (edge.proxy);
  * the gateway keeps its own checks, and the same test proves they use these numbers and sentences.

MB is 1,000,000 bytes, as in the gateway's checks.
"""
from __future__ import annotations

from dataclasses import dataclass

MB = 1_000_000


@dataclass(frozen=True)
class Limit:
    key: str            # the name uploads.js uses
    path: str           # the gateway route
    part: str           # the ?part= value it applies to ("" for a route without parts)
    bytes: int
    message: str


LIMITS = (
    Limit("roster", "/catalog/roster/upload", "", 5 * MB, "That file is too large (5 MB limit)."),
    Limit("questionList", "/catalog/question-list/upload", "", 20 * MB, "That file is too large (20 MB limit)."),
    Limit("material", "/catalog/materials/upload", "", 60 * MB, "That file is too large (60 MB limit)."),
    Limit("background", "/catalog/background/upload", "", 20 * MB, "That image is too large (20 MB limit)."),
    Limit("avatarPhoto", "/catalog/avatar/upload", "photo", 15 * MB, "That photo is too large (15 MB limit)."),
    Limit("avatarVoice", "/catalog/avatar/upload", "voice", 25 * MB, "That recording is too large (25 MB limit)."),
)
UPLOAD_PATHS = frozenset(limit.path for limit in LIMITS)
# A spoken answer (the student's recording, POST /interview/answer_audio) is not one of the professor's file uploads,
# so it has no row in the page's table above. Its limit is the gateway's own 30 MiB (30 * 1024 * 1024 bytes, said as
# "30 MB"), checked by gateway.Handler.answer_audio and, since 2026-11-24, by the edge before the body is read.
SPOKEN_ANSWER = Limit("answerAudio", "/interview/answer_audio", "", 30 * 1024 * 1024,
                      "The answer recording exceeds the 30 MB limit.")


def find(path: str, part: str = "") -> Limit | None:
    """The limit for a gateway route (and its ?part=), or None for a route that is not a file upload. An upload
    route with an unknown part gets that route's largest limit: the gateway refuses the part itself. A spoken answer
    gets SPOKEN_ANSWER."""
    if path == SPOKEN_ANSWER.path:
        return SPOKEN_ANSWER
    rows = [limit for limit in LIMITS if limit.path == path]
    if not rows:
        return None
    for limit in rows:
        if limit.part == (part or ""):
            return limit
    return max(rows, key=lambda limit: limit.bytes)
