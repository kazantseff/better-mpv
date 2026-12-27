"""File-local picture controls. Keep the user's own shader chain intact."""

import os
from typing import Any

from config import number
from i18n import tr
from shader_assets import ASSETS

from .ipc import MpvIpc, PlayerError

SHADERS = {name: asset.path for name, asset in ASSETS.items()}
_PRESETS = {os.path.normcase(str(path)): name for name, path in SHADERS.items()}

def preset_for(path: str) -> str:
    return _PRESETS.get(os.path.normcase(path), "")

def current_shader(paths: Any) -> str:
    if isinstance(paths, list):
        for path in reversed(paths):
            if isinstance(path, str) and (name := preset_for(path)):
                return name
    return "off"

def artcnn_scale(props: dict[str, Any]) -> bool:
    # Mirror the shader's //!WHEN on both axes, excluding the letterbox bars.
    area = props.get("osd-dimensions")
    if not isinstance(area, dict):
        return False
    width = number(area.get("w")) - number(area.get("ml")) - number(area.get("mr"))
    height = number(area.get("h")) - number(area.get("mt")) - number(area.get("mb"))
    return 0 < number(props.get("width")) * 1.3 < width and 0 < number(props.get("height")) * 1.3 < height

def set_shader(ipc: MpvIpc, name: str, *, restore: bool = False) -> None:
    if name != "off" and name not in SHADERS:
        raise PlayerError(tr("Неизвестный шейдер"))
    paths = ipc.get_property("glsl-shaders")
    if not isinstance(paths, list) or not all(isinstance(path, str) for path in paths):
        raise PlayerError(tr("Не удалось прочитать список шейдеров mpv"))
    selected = [path for path in paths if not preset_for(path)]
    if name != "off":
        if not ASSETS[name].installed():
            if restore:
                return
            raise PlayerError(tr("Шейдер недоступен. Запустите setup.bat ещё раз."))
        selected.append(str(SHADERS[name]))
    if selected != paths:
        ipc.command(["set_property", "file-local-options/glsl-shaders", selected])
