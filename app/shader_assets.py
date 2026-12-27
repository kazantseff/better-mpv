"""Install optional, version-pinned mpv shaders during setup. Playback only checks local files."""

import hashlib
import http.client
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parent / "shaders"
ANIME4K = "https://raw.githubusercontent.com/bloc97/Anime4K/7684e9586f8dcc738af08a1cdceb024cc184f426/glsl/Restore"
ARTCNN = "https://raw.githubusercontent.com/Artoriuz/ArtCNN/d842d656518df4c78062c4411b116264aeff243c/GLSL"
MAX_BYTES = 1024 * 1024

def download(url: str) -> bytes:
    def fetch() -> bytes:
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.read(MAX_BYTES + 1)

    try:
        return fetch()
    except (OSError, http.client.HTTPException):
        return fetch()

def split_artcnn(source: bytes) -> bytes:
    """Split the pinned final convolution into two groups of four input pairs for D3D11."""
    lines = source.decode("utf-8").splitlines()
    start = lines.index("//!DESC ArtCNN C4F32 (Conv2D-6)")
    middle = lines.index("//!BIND conv2d_4", start)
    save = lines.index("//!SAVE conv2d_6_0", middle)
    bias = lines.index("vec4 hook() {", save) + 1
    split = bias + 1 + 4 * 9  # Four 3×3 kernels, accumulated in upstream order.
    first = lines[:middle] + ["//!SAVE artcnn_partial"] + lines[save + 1:split] + ["    return result;", "}", ""]
    second = ["//!DESC ArtCNN C4F32 (Conv2D-6 continued)", "//!HOOK LUMA", "//!BIND artcnn_partial"]
    second += lines[middle:bias] + ["    vec4 result = artcnn_partial_texOff(vec2(0));"] + lines[split:]
    return ("\n".join(first + second).rstrip() + "\n").encode("utf-8")

@dataclass(frozen=True)
class Shader:
    url: str
    source_hash: str
    patched_hash: str = ""

    @property
    def path(self) -> Path:
        return DIRECTORY / self.url.rsplit("/", 1)[1]

    def installed(self) -> bool:
        try:
            if not self.path.is_file() or self.path.stat().st_size > MAX_BYTES:
                return False
            return hashlib.sha256(self.path.read_bytes()).hexdigest() == (self.patched_hash or self.source_hash)
        except OSError:
            return False

    def install(self) -> None:
        if self.installed():
            return
        print(f"Downloading {self.path.name}...", flush=True)
        data = download(self.url)
        if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != self.source_hash:
            raise ValueError("download checksum mismatch")
        if self.patched_hash:
            data = split_artcnn(data)
            if hashlib.sha256(data).hexdigest() != self.patched_hash:
                raise ValueError("Direct3D patch checksum mismatch")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.path.parent) as tmp:
            staged = Path(tmp) / self.path.name
            staged.write_bytes(data)
            staged.replace(self.path)

ASSETS = {
    "soft": Shader(f"{ANIME4K}/Anime4K_Restore_CNN_Soft_L.glsl",
                   "8f2a5c73b526c6e4c67bce0366f7dcd7410bfa4a31e718240d86f53660788e63"),
    "sharp": Shader(f"{ANIME4K}/Anime4K_Restore_CNN_L.glsl",
                    "d6efe215e6ee8af1ec560478a91afc1df83fac4ba43b2c806ee61ca2267ed674"),
    "artcnn": Shader(f"{ARTCNN}/ArtCNN_C4F32.glsl", "27587f3a9340d97511fd2495f61e19ccdd9f42e9aea24ba51762f94191a098d2",
                     "2b405e524c430ff10018e99054f59f6a5be8a00a44e0bf1887989b768c6f1f55"),
}

def install_shaders() -> None:
    for shader in ASSETS.values():
        try:
            shader.install()
        except (OSError, http.client.HTTPException, ValueError) as exc:
            print(f"Warning: {shader.path.name} unavailable ({exc}). Run setup.bat again to retry.")

if __name__ == "__main__":
    install_shaders()
