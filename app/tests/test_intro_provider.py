"""Intro detection, optional playback prompts and bounded provider reads."""
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from network_io import JSON_LIMIT
from playback import read_snapshot
from playback.commands import PlayerCommands, launch_arguments
from playback.ipc import MpvIpc
from player import PlayerManager

script = Path(__file__).resolve().parents[2] / "mpv/intro_skip/intro_skip_helper.py"
spec = importlib.util.spec_from_file_location("intro_skip_helper", script)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


class IntroProviderTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" and os.environ.get("BETTER_MPV_MPV_EXE"), "requires Windows mpv")
    def test_embedded_prompt_waits_for_acceptance_and_returns_after_seek(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media = root / "S01E01.y4m"
            media.write_bytes(b"YUV4MPEG2 W16 H16 F25:1 Ip A1:1 C420jpeg\n" + (b"FRAME\n" + bytes(384)) * 500)
            provider = root / "timestamps.py"
            intervals = [
                dict(kind="opening", start=1, end=12),
                dict(kind="ending", start=14, end=17),
                dict(kind="ending", start=12.5, end=13),
            ]
            response = json.dumps(dict(ok=True, intervals=intervals))
            provider.write_text(f"print({response!r})")
            lua = script.parents[1] / "scripts" / "intro_skip.lua"
            resume = root / "watch_progress.json"
            ledger = root / "watch_time.jsonl"
            following = root / "S01E02.y4m"
            following.write_bytes(media.read_bytes())
            pipe = r"\\.\pipe\intro-" + uuid.uuid4().hex
            # Use the embedded script options with null playback and no user configuration.
            args = launch_arguments(os.environ["BETTER_MPV_MPV_EXE"], pipe, [
                "--no-config", "--no-load-scripts", "--vo=null", "--force-window=no", "--ao=null", "--pause",
                f"--script={lua}", f"--script-opts=intro_skip-python_exe={sys.executable},intro_skip-helper_path={provider}",
                f"--script={lua.parent / 'resume_last.lua'}", f"--script={lua.parent / 'watch_time.lua'}",
                f"--script-opts=resume_last-auto_next=no,resume_last-state_file={resume},"
                f"resume_last-history_file={root / 'history.jsonl'},watch_time-ledger_file={ledger}",
                str(media),
            ], {}, video_handle=1)
            ipc = MpvIpc(pipe)
            commands = PlayerCommands({})

            def wait_for(condition):
                deadline = time.monotonic() + 6
                while not condition():
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.05)

            def active():
                return ipc.get_property("user-data/better_mpv/intro_skip_active")

            with subprocess.Popen(args, cwd=root, creationflags=subprocess.CREATE_NO_WINDOW) as proc:
                try:
                    ipc.connect(6)
                    wait_for(lambda: ipc.get_property("duration") == 20)
                    commands.dispatch(ipc, "seek", {"position": 2})
                    wait_for(active)
                    commands.dispatch(ipc, "pause", {"paused": False})
                    wait_for(lambda: ipc.get_property("time-pos") >= 5)
                    commands.dispatch(ipc, "pause", {"paused": True})
                    self.assertLess(ipc.get_property("time-pos"), 12)
                    self.assertTrue(active())
                    commands.dispatch(ipc, "seek", {"position": 0})
                    wait_for(lambda: active() is False)
                    commands.dispatch(ipc, "seek", {"position": 3})
                    wait_for(active)
                    commands.dispatch(ipc, "skip_accept", {})
                    wait_for(lambda: active() is False and abs(ipc.get_property("time-pos") - 12) < 0.1)
                    commands.dispatch(ipc, "seek", {"position": 15})
                    wait_for(active)
                    self.assertEqual(ipc.get_property("user-data/better_mpv/intro_skip_kind"), "ending")
                    commands.dispatch(ipc, "skip_accept", {})
                    wait_for(lambda: active() is False and abs(ipc.get_property("time-pos") - 17) < 0.1)
                    state = read_snapshot(ipc, embedded=True, process_id=proc.pid, level_label="", night_label="")
                    self.assertEqual(state["outro_end"], 17)
                    manager = PlayerManager({"control_dir": tmp})
                    manager._ipc = ipc
                    manager.play(str(following), after_outro=str(media))
                    self.assertEqual(ipc.get_property("path"), str(following))
                    wait_for(lambda: ledger.exists() and '"outro_complete"' in ledger.read_text(encoding="utf-8"))
                    events = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
                    first = [event for event in events if event["path"] == str(media)]
                    self.assertTrue(first[-1]["outro_complete"])
                    self.assertFalse(first[-1]["eof"])
                    self.assertEqual(first[-1]["id"], first[-2]["id"])
                    self.assertEqual(first[-1]["total"], first[-2]["total"])

                    def resume_finished():
                        if not resume.exists():
                            return False
                        entries = json.loads(resume.read_text(encoding="utf-8"))["entries"].values()
                        return any(row["path"] == str(media) and row["finished"] for row in entries)

                    wait_for(resume_finished)
                    ipc.command(["stop"])
                    wait_for(lambda: not ipc.get_property("user-data/better_mpv/outro"))
                finally:
                    ipc.close()
                    proc.terminate()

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
