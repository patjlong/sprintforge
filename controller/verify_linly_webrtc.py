#!/usr/bin/env python3
"""One transient, no-media-save smoke test for the local Linly avatar service."""

from __future__ import annotations

import asyncio
import json

import aiohttp
from aiortc import RTCPeerConnection, RTCSessionDescription


async def main() -> int:
    pc = RTCPeerConnection()
    pc.addTransceiver("audio", direction="recvonly")
    pc.addTransceiver("video", direction="recvonly")
    try:
        offer = await pc.createOffer()
        await pc.setLocalDescription(offer)
        async with aiohttp.ClientSession() as client:
            async with client.post(
                "http://127.0.0.1:38110/offer",
                json={"sdp": pc.localDescription.sdp, "type": pc.localDescription.type},
                timeout=aiohttp.ClientTimeout(total=45),
            ) as response:
                response.raise_for_status()
                answer = await response.json()
            await pc.setRemoteDescription(
                RTCSessionDescription(sdp=answer["sdp"], type=answer["type"])
            )
            await asyncio.sleep(1)
            async with client.post(
                "http://127.0.0.1:38110/human",
                json={
                    "sessionid": answer["sessionid"],
                    "type": "chat",
                    "text": "Reply with exactly: Linly avatar pipeline ready.",
                },
                timeout=aiohttp.ClientTimeout(total=120),
            ) as response:
                response.raise_for_status()
                result = await response.json()
        print(json.dumps({"sessionid": answer["sessionid"], "response": result["response"]}))
        return 0
    finally:
        await pc.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
