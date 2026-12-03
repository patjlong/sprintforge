# Linly-Talker-Stream (https://github.com/Kedreamix/Linly-Talker-Stream). Copyright [Linly-talker-stream@kedreamix]. Apache-2.0.
# Based on LiveTalking (C) 2024 LiveTalking@lipku https://github.com/lipku/LiveTalking (Apache-2.0).
# Modified for SprintForge (2026-09-24): /offer takes an optional avatar_id (a folder under
# data/avatars/, loaded on first use and kept in memory), and no STUN server is used unless POC_STUN is set.
# Modified for SprintForge (2026-10-13): with SF_PROFILE box or laptop8g, /offer answers 409 while
# app.max_session sessions are live, and a session that fails, closes, errors during setup or never
# connects frees its slot. Each session records the avatar folder it renders (for clips and the stamp).
# Modified for SprintForge (2026-10-14): on those profiles an unknown avatar_id answers 409 instead of
# falling back to the default avatar, and the slot check and add_session run under one lock, so two
# simultaneous offers cannot both get in.

"""WebRTC 相关路由"""
import json
from aiohttp import web
from aiortc import RTCPeerConnection, RTCSessionDescription, RTCIceServer, RTCConfiguration
from aiortc.rtcrtpsender import RTCRtpSender
import asyncio
import time

from src.utils.webrtc import HumanPlayer
from src.avatars.factory import create_avatar
from src.utils.logging import logger
from src.server.state import state
from src.server.utils import randN
from src.utils.paths import is_box_profile, sf_profile

import os
import re

# SprintForge POC: each connection may name its avatar (a folder under data/avatars/). Avatars other
# than the configured default are loaded on first use and kept in memory for later sessions.
_avatar_cache: dict = {}


class UnknownAvatar(Exception):
    """An avatar_id that names no avatar this backend can render (box-like profiles only)."""


def _avatar_choice(avatar_id) -> str:
    """The avatar folder a connection renders. Nothing or the default name picks the default avatar.

    An avatar_id that names no loadable avatar falls back to the default on the laptop profile (as it
    always did) and raises UnknownAvatar on the box-like profiles (contract section 6), which never
    fall back. Only a wav2lip backend can load an avatar other than the default.
    """
    default = state.config.model.avatar_id
    if not avatar_id or avatar_id == default:
        return default
    if state.config.model.type != "wav2lip":
        if is_box_profile():
            raise UnknownAvatar(str(avatar_id))
        return default
    name = str(avatar_id)
    if is_box_profile():
        from .health import avatar_capabilities
        if name not in avatar_capabilities()["loadable_avatars"]:
            raise UnknownAvatar(name[:64])
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) or not os.path.isdir(f"./data/avatars/{name}"):
        if is_box_profile():
            logger.warning("[avatar] unknown avatar %.64r refused", avatar_id)
            raise UnknownAvatar(name[:64])
        logger.warning(f"[avatar] unknown avatar {avatar_id!r}; using {default}")
        return default
    return name


def _load_avatar(name):
    """Avatar data for a folder name from _avatar_choice (loaded on first use, then kept)."""
    if name == state.config.model.avatar_id:
        return state.avatar
    if name not in _avatar_cache:
        from src.avatars.wav2lip.avatar import load_avatar
        logger.info(f"[avatar] loading {name}")
        _avatar_cache[name] = load_avatar(name)
    return _avatar_cache[name]


def _avatar_for(avatar_id):
    """(avatar folder name, avatar data) for a connection; unknown names fall back to the default on the
    laptop profile and raise UnknownAvatar on the box-like profiles."""
    name = _avatar_choice(avatar_id)
    return name, _load_avatar(name)


def _ice_servers():
    if is_box_profile():
        return []
    # Everything runs on this laptop, so no outside STUN server by default (upstream contacted
    # stun.miwifi.com on every connection). Set POC_STUN to a stun: URL to opt back in.
    stun = os.environ.get("POC_STUN", "").strip()
    return [RTCIceServer(urls=stun)] if stun else []


# SprintForge box: one exam at a time. Only on the box and Docker profiles, so the laptop keeps its old
# behaviour (any number of sessions).
_SINGLE_SESSION_PROFILES = ("box", "laptop8g")
_CLOSE_GRACE_S = 3.0      # a browser that just closed its old connection gets this long to finish closing
_CONNECT_GRACE_S = 60.0   # a session that has not connected by then is closed and frees the slot


def _single_session() -> bool:
    return sf_profile() in _SINGLE_SESSION_PROFILES


_offer_lock = None
_offer_lock_loop = None


def _slot_lock() -> asyncio.Lock:
    """The lock that makes the slot check and add_session one step. One per event loop (a lock waited on
    in one loop cannot be reused in another, which only matters to tests that start several loops)."""
    global _offer_lock, _offer_lock_loop
    loop = asyncio.get_running_loop()
    if _offer_lock is None or _offer_lock_loop is not loop:
        _offer_lock, _offer_lock_loop = asyncio.Lock(), loop
    return _offer_lock


async def _slot_taken() -> bool:
    limit = max(1, int(getattr(state.config.app, "max_session", 1) or 1))
    deadline = time.monotonic() + _CLOSE_GRACE_S
    while len(state.avatar_streams) >= limit:
        if time.monotonic() >= deadline:
            return True
        await asyncio.sleep(0.1)
    return False


async def _end_session(pc, sessionid):
    if pc is not None:
        await pc.close()
        state.remove_peer_connection(pc)
    state.remove_session(sessionid)


async def _close_if_never_connected(pc, sessionid):
    await asyncio.sleep(_CONNECT_GRACE_S)
    if pc.connectionState in ("new", "connecting"):
        logger.info('sessionid=%d did not connect within %ds; closing it', sessionid, int(_CONNECT_GRACE_S))
        await _end_session(pc, sessionid)


async def offer(request):
    """处理 WebRTC offer 请求"""
    params = await request.json()
    offer = RTCSessionDescription(sdp=params["sdp"], type=params["type"])

    # Box-like profiles never fall back to the default avatar: an unknown avatar_id is refused before it
    # can take the slot.
    try:
        avatar_id = _avatar_choice(params.get("avatar_id"))
    except UnknownAvatar:
        logger.info('offer refused: unknown avatar_id')
        return web.json_response({"error": "unknown avatar"}, status=409)

    sessionid = randN(6)
    if _single_session():
        # One lock around the check and the add: two simultaneous offers cannot both see a free slot.
        async with _slot_lock():
            if await _slot_taken():
                logger.info('offer refused: a session is already live')
                return web.json_response({"error": "session already live"}, status=409)
            state.add_session(sessionid, None)
    else:
        state.add_session(sessionid, None)
    logger.info('sessionid=%d, session num=%d', sessionid, len(state.avatar_streams))
    pc = None
    try:
        # 创建 avatar 可能耗时，放线程池
        loop = asyncio.get_event_loop()
        avatar_data = await loop.run_in_executor(None, _load_avatar, avatar_id)
        avatar_stream = await loop.run_in_executor(
            None, create_avatar, state.config, state.model, avatar_data, sessionid
        )
        avatar_stream.avatar_id = avatar_id
        state.add_session(sessionid, avatar_stream)

        pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=_ice_servers()))
        state.add_peer_connection(pc)

        @pc.on("connectionstatechange")
        async def on_connectionstatechange():
            logger.info("Connection state is %s" % pc.connectionState)
            if pc.connectionState == "failed":
                await pc.close()
                state.remove_peer_connection(pc)
                state.remove_session(sessionid)
            if pc.connectionState == "closed":
                state.remove_peer_connection(pc)
                state.remove_session(sessionid)

        player = HumanPlayer(state.avatar_streams[sessionid])
        audio_sender = pc.addTrack(player.audio)
        video_sender = pc.addTrack(player.video)

        capabilities = RTCRtpSender.getCapabilities("video")
        preferences = list(filter(lambda x: x.name == "H264", capabilities.codecs))
        preferences += list(filter(lambda x: x.name == "VP8", capabilities.codecs))
        preferences += list(filter(lambda x: x.name == "rtx", capabilities.codecs))
        transceiver = pc.getTransceivers()[1]
        transceiver.setCodecPreferences(preferences)

        await pc.setRemoteDescription(offer)
        answer = await pc.createAnswer()
        await pc.setLocalDescription(answer)
    except Exception:
        await _end_session(pc, sessionid)  # setup failed part way: free the slot
        raise
    if _single_session():
        asyncio.ensure_future(_close_if_never_connected(pc, sessionid))

    return web.Response(
        content_type="application/json",
        text=json.dumps(
            {"sdp": pc.localDescription.sdp, "type": pc.localDescription.type, "sessionid": sessionid}
        ),
    )
