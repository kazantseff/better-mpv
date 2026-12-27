"""File-local picture controls. Keep the user's own shader chain intact."""

import os
from pathlib import Path
from typing import Any

from config import number
from i18n import tr

from .ipc import MpvIpc, PlayerError

_DIR = Path(__file__).resolve().parents[1] / "shaders"
SHADERS = {
    "soft": _DIR / "Anime4K_Restore_CNN_Soft_L.glsl",
    "sharp": _DIR / "Anime4K_Restore_CNN_L.glsl",
    "artcnn": _DIR / "ArtCNN_C4F32.glsl",
}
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

def set_shader(ipc: MpvIpc, name: str) -> None:
    if name != "off" and name not in SHADERS:
        raise PlayerError(tr("Неизвестный шейдер"))
    paths = ipc.get_property("glsl-shaders")
    if not isinstance(paths, list) or not all(isinstance(path, str) for path in paths):
        raise PlayerError(tr("Не удалось прочитать список шейдеров mpv"))
    selected = [path for path in paths if not preset_for(path)]
    if name != "off":
        shader = SHADERS[name]
        if not shader.is_file():
            raise PlayerError(tr("Файл шейдера не найден"))
        selected.append(str(shader))
    if selected != paths:
        ipc.command(["set_property", "file-local-options/glsl-shaders", selected])
