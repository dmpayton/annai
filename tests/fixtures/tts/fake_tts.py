"""A stand-in TTS engine for the tests: writes a 0.5 s 440 Hz tone to the path after ``--out``.

The text comes from the argument after ``--text`` when given, else from stdin. Each call
appends one JSON line ``{"argv": [...], "text": "..."}`` to the file named by
``FAKE_TTS_LOG`` (when set). ``FAKE_TTS_MODE`` makes it misbehave: ``fail`` (stderr lines,
exit 3), ``empty`` (writes a 0-byte file, exit 0), ``sleep`` (sleeps 30 s) or ``exclusive`` (exit 4
when the output file exists, like an engine that refuses to overwrite)."""

import json
import math
import os
import struct
import sys
import time
import wave

RATE = 22050
SECONDS = 0.5


def main() -> int:
    args = sys.argv[1:]
    out = args[args.index("--out") + 1]
    text = args[args.index("--text") + 1] if "--text" in args else sys.stdin.read()
    log = os.environ.get("FAKE_TTS_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"argv": sys.argv, "text": text}) + "\n")
    mode = os.environ.get("FAKE_TTS_MODE", "")
    if mode == "fail":
        for i in range(1, 8):
            print(f"engine line {i}", file=sys.stderr)
        return 3
    if mode == "sleep":
        print("about to hang", file=sys.stderr, flush=True)
        time.sleep(30)
    if mode == "exclusive" and os.path.exists(out):
        print("refusing to overwrite", out, file=sys.stderr)
        return 4
    if mode == "empty":
        open(out, "wb").close()
        return 0
    frames = b"".join(struct.pack("<h", int(0.5 * 32767 * math.sin(2 * math.pi * 440 * i / RATE)))
                      for i in range(int(SECONDS * RATE)))
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(frames)
    return 0


if __name__ == "__main__":
    sys.exit(main())
