"""POST /play_clip: play a pre-rendered clip on a live session (SprintForge 2026-10-13, contract section 6).

Body {"sessionid": int, "clip": "<clip id>", "voice": "<voice id>" (optional, default "default"),
"interrupt": bool (optional, like /human)}. The clip is loaded from $SF_CLIPS_DIR/<voice>/<clip id>/ on
first use and queued behind the lines already queued for that session, so it keeps its place among
/human echo lines. Answers 200 {"ok": true, "duration_s": float}, 404 {"ok": false, "error": "no such
clip"} (or "no such session"), or 409 when the clip cannot play on the running avatar.
"""
import asyncio

from aiohttp import web

from src.avatars.clips import ClipIncompatible, ClipNotFound, load_clip
from src.server.state import state
from src.utils.logging import logger

_CLIP_MODELS = ("wav2lip", "musetalk")


def _fail(status: int, error: str):
    return web.json_response({"ok": False, "error": error}, status=status)


async def play_clip(request):
    try:
        params = await request.json()
        sessionid = int(params.get("sessionid", 0))
    except (ValueError, TypeError, AttributeError):
        return _fail(400, "bad request")
    avatar_stream = state.avatar_streams.get(sessionid)
    if avatar_stream is None:
        return _fail(404, "no such session")
    if state.config.model.type not in _CLIP_MODELS:
        return _fail(409, f"clips need a wav2lip or musetalk avatar, not {state.config.model.type}")
    voice = params.get("voice") or "default"
    try:
        clip = await asyncio.get_event_loop().run_in_executor(None, load_clip, voice, params.get("clip"))
    except ClipNotFound:
        return _fail(404, "no such clip")
    except ClipIncompatible as exc:
        return _fail(409, str(exc))
    except Exception as exc:  # a damaged wav or image
        logger.warning(f"[clip] {voice}/{params.get('clip')} could not be read: {exc}")
        return _fail(500, "clip could not be read")
    problem = avatar_stream.clip_problem(clip)
    if problem:
        return _fail(409, problem)
    if params.get("interrupt"):
        avatar_stream.flush_talk()
    avatar_stream.play_clip(clip)
    logger.info(f"[clip] sessionid={sessionid} queued {clip.key} ({clip.duration_s:.2f}s)")
    return web.json_response({"ok": True, "duration_s": clip.duration_s})
