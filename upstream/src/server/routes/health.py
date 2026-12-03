"""健康检查路由"""
import json
from pathlib import Path
from aiohttp import web

from src.server.state import state
from src.utils.paths import is_box_profile


def avatar_capabilities():
    if not state.config:
        return {"model_type": None, "loadable_avatars": []}
    model = state.config.model
    loadable = [model.avatar_id] if state.server_ready else []
    if model.type == "wav2lip" and state.server_ready:
        for folder in Path("data/avatars").glob("*"):
            if (folder / "coords.pkl").is_file() and any((folder / "full_imgs").glob("*")) and any((folder / "face_imgs").glob("*")):
                loadable.append(folder.name)
    return {"model_type": model.type, "loadable_avatars": sorted(set(loadable))}


async def health_check(request):
    """健康检查接口，用于前端判断后端是否完全启动"""
    return web.Response(
        content_type="application/json",
        text=json.dumps(
            {
                "code": 0, 
                "ready": state.server_ready,
                **(avatar_capabilities() if is_box_profile() else {})
            }
        ),
    )
