"""Standalone mpv helper uses the same bounded reads as the desktop app."""
import importlib.util
import io
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from network_io import JSON_LIMIT

script = Path(__file__).resolve().parents[2] / "mpv/intro_skip/intro_skip_helper.py"
spec = importlib.util.spec_from_file_location("intro_skip_helper", script)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


class IntroProviderTests(unittest.TestCase):
    def test_limit_is_enforced_before_decoding(self):
        self.assertEqual(helper.JSON_LIMIT, JSON_LIMIT)
        with patch.object(helper, "JSON_LIMIT", 4), patch("urllib.request.urlopen") as fetch:
            response = fetch.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b"null"
            self.assertEqual(helper.http_json("https://example.invalid"), (200, None))
            response.read.assert_called_once_with(5)
            response.read.return_value = b"null "
            with self.assertRaisesRegex(helper.ProviderError, "too large"):
                helper.http_json("https://example.invalid")

    def test_error_retains_only_status_and_closes_response(self):
        body = io.BytesIO(b"private echo")
        error = HTTPError("https://example.invalid", 404, "private", {}, body)
        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaisesRegex(helper.ProviderError, "^HTTP 404$"):
                helper.http_json("https://example.invalid")
        self.assertTrue(body.closed)
