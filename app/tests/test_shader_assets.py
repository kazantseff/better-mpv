"""Exercise setup without GitHub, the user's shader directory or mpv."""
import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import shader_assets as assets


def digest(data):
    return hashlib.sha256(data).hexdigest()


class ShaderInstallTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.folder = Path(root) / "shaders"
        self.enterContext(patch.object(assets, "DIRECTORY", self.folder))
        self.request = self.enterContext(patch("urllib.request.urlopen"))
        self.output = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.data = b"// synthetic shader\n"
        self.shader = assets.Shader("https://example.invalid/test.glsl", digest(self.data))

    def test_verified_files_skip_network_and_damaged_files_are_repaired(self):
        self.request.side_effect = [io.BytesIO(self.data), io.BytesIO(self.data)]
        self.shader.install()
        self.assertEqual(self.shader.path.read_bytes(), self.data)
        self.shader.install()
        self.assertEqual(self.request.call_count, 1)
        self.shader.path.write_bytes(b"damaged")
        self.assertFalse(self.shader.installed())
        self.shader.install()
        self.assertTrue(self.shader.installed())
        self.assertEqual(self.request.call_count, 2)

    def test_offline_failure_does_not_block_another_shader(self):
        other = assets.Shader("https://example.invalid/other.glsl", digest(self.data))
        self.request.side_effect = [TimeoutError(), TimeoutError(), io.BytesIO(self.data)]
        with patch.object(assets, "ASSETS", {"first": self.shader, "second": other}):
            assets.install_shaders()
        self.assertIn("setup.bat", self.output.getvalue())
        self.assertFalse(self.shader.path.exists())
        self.assertTrue(other.installed())

    def test_bad_source_or_patch_never_replaces_existing_file(self):
        self.folder.mkdir()
        self.shader.path.write_bytes(b"prior")
        shader = assets.Shader(self.shader.url, digest(self.data), digest(b"expected"))
        self.request.side_effect = [io.BytesIO(b"unexpected"), io.BytesIO(self.data)]
        with patch.object(assets, "split_artcnn", return_value=b"wrong") as transform:
            with self.assertRaisesRegex(ValueError, "download"):
                shader.install()
            transform.assert_not_called()
            with self.assertRaisesRegex(ValueError, "patch"):
                shader.install()
        self.assertEqual(self.shader.path.read_bytes(), b"prior")
        self.assertFalse(shader.installed())

    def test_transient_failure_retries_then_splits_final_convolution(self):
        bindings = [f"//!BIND conv2d_{n}" for n in range(8)]
        terms = [f"    result += term_{n};" for n in range(72)]
        source = "\n".join(["// license", "//!DESC ArtCNN C4F32 (Conv2D-6)", "//!HOOK LUMA",
                            *bindings, "//!SAVE conv2d_6_0", "//!WIDTH LUMA.w", "vec4 hook() {",
                            "    vec4 result = bias;", *terms, "    return result;", "}"]).encode()
        patched = assets.split_artcnn(source)
        shader = assets.Shader(self.shader.url, digest(source), digest(patched))
        self.request.side_effect = [TimeoutError(), io.BytesIO(source)]
        shader.install()
        self.assertTrue(shader.installed())
        first, second = shader.path.read_text().split("//!DESC ArtCNN C4F32 (Conv2D-6 continued)")
        self.assertTrue(first.startswith("// license"))
        self.assertIn("//!SAVE artcnn_partial", first)
        self.assertIn("//!BIND artcnn_partial", second)
        self.assertIn("//!SAVE conv2d_6_0", second)
        self.assertIn("result = artcnn_partial_texOff", second)
        self.assertEqual([line for line in first.splitlines() if "+=" in line], terms[:36])
        self.assertEqual([line for line in second.splitlines() if "+=" in line], terms[36:])
