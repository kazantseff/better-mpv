"""Measure real decoded samples from mpv with an isolated, generated signal."""
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from player import LEVEL_FILTER


def run(exe):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / "signal.wav"
        hz = 48000
        with wave.open(str(source), "wb") as stream:
            stream.setparams((2, 2, hz, 0, "NONE", "NONE"))
            for gain in (.015, .96, .015):
                stream.writeframes(b"".join(struct.pack("<hh", *([int(32767 * gain * math.sin(
                    2 * math.pi * 440 * i / hz))] * 2)) for i in range(2 * hz)))
        results = []
        for enabled in (False, True):
            dest = root / f"{enabled}.raw"
            subprocess.run([exe, "--no-config", "--no-load-scripts", "--ao=pcm",
                            "--ao-pcm-waveheader=no", "--ao-pcm-file=" + str(dest),
                            "--audio-format=float", "--no-video", "--no-input-terminal", "--keep-open=no", "--idle=no", "--msg-level=all=warn",
                            *(["--af=" + LEVEL_FILTER] if enabled else []), str(source)],
                           stdin=subprocess.DEVNULL, check=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            samples = memoryview(dest.read_bytes()).cast("f")
            assert abs(len(samples) - hz * 12) < 1000, len(samples)
            rms = []
            for n in (1, 3, 5):
                segment = samples[2*n*hz:(2*n+1)*hz]
                rms.append(10 * math.log10(sum(v*v for v in segment)/len(segment)))
            peak = max(map(abs, samples))
            print("filter", enabled, "dBFS", [round(v,2) for v in rms], "peak", round(peak,4))
            results.append(rms)
            if enabled:
                assert peak < .91 and abs(rms[0]-rms[2]) < 1
        before, after = results
        assert after[0] > before[0]+5 and after[1] < before[1]-5
        assert after[1]-after[0] < before[1]-before[0]-12


if __name__ == "__main__":
    run(sys.argv[1])
