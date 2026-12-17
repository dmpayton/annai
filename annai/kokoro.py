"""The Kokoro runner: ``python -m annai.kokoro --engine onnx|torch --voice V --model-dir D
--out WAV``, text on stdin (UTF-8). Writes a mono 16-bit PCM wav, or exits non-zero with one
line on stderr. The engine libraries are imported only inside the engine functions, so
importing this module needs neither extra. Phonemes arrive inline in misaki's link form,
``[Visalia](/vaɪˈsɛɪljə/)``."""

import argparse
import os
import re
import sys
import wave
from pathlib import Path

from annai.kokoro_voices import LANG_ONNX, MODEL_FILES

RATE = 24000
MARKUP = re.compile(r"\[([^\]]+)\]\(/([^/]+)/\)")
# longest first: misaki spells these IPA diphthongs and affricates as one symbol
_MISAKI = (("eɪ", "A"), ("aɪ", "I"), ("oʊ", "O"), ("aʊ", "W"), ("ɔɪ", "Y"),
           ("dʒ", "ʤ"), ("tʃ", "ʧ"))


def ipa_to_misaki(ipa: str) -> str:
    """IPA to misaki's alphabet; stress and length marks and other symbols are unchanged."""
    for src, dst in _MISAKI:
        ipa = ipa.replace(src, dst)
    return ipa


def split_markup(text: str) -> list[tuple[str, bool]]:
    """The text as ``(text, is_phonemes)`` segments; a markup becomes its IPA."""
    out: list[tuple[str, bool]] = []
    pos = 0
    for m in MARKUP.finditer(text):
        if m.start() > pos:
            out.append((text[pos:m.start()], False))
        out.append((m.group(2), True))
        pos = m.end()
    if pos < len(text):
        out.append((text[pos:], False))
    return out


def _fail(message: str) -> "None":
    print(f"annai.kokoro: {message}", file=sys.stderr)
    raise SystemExit(1)


def _onnx(text: str, voice: str, model_dir: Path):
    try:
        from kokoro_onnx import Kokoro
    except ImportError:
        _fail("kokoro-onnx is not installed: uv tool install 'annai[kokoro]'")
    files = {f.name: model_dir / f.name for f in MODEL_FILES["kokoro"]}
    model = Kokoro(str(files["kokoro-v1.0.onnx"]), str(files["voices-v1.0.bin"]))
    lang = LANG_ONNX[voice[0]]
    segments = split_markup(text)
    if all(not is_ph for _, is_ph in segments):
        return model.create(text, voice=voice, speed=1.0, lang=lang)
    parts = [seg.strip() if is_ph else model.tokenizer.phonemize(seg, lang)
             for seg, is_ph in segments]
    return model.create(" ".join(p for p in parts if p), voice=voice, speed=1.0, lang=lang,
                        is_phonemes=True)


def _torch(text: str, voice: str, model_dir: Path):
    if os.environ.get("ANNAI_OFFLINE"):
        os.environ["HF_HUB_OFFLINE"] = "1"
    try:
        from kokoro import KModel, KPipeline
    except ImportError:
        _fail("kokoro is not installed: uv tool install 'annai[kokoro-torch]'")
    import numpy as np

    text = MARKUP.sub(lambda m: f"[{m.group(1)}](/{ipa_to_misaki(m.group(2))}/)", text)
    model = KModel(repo_id="hexgrad/Kokoro-82M", config=str(model_dir / "config.json"),
                   model=str(model_dir / "kokoro-v1_0.pth"))
    pipeline = KPipeline(lang_code=voice[0], repo_id="hexgrad/Kokoro-82M", model=model)
    chunks = [r.audio.numpy() for r in pipeline(text, voice=str(model_dir / "voices" /
                                                               f"{voice}.pt"))
              if r.audio is not None]
    if not chunks:
        _fail("no audio produced")
    return np.concatenate(chunks), RATE


def _write(path: Path, samples, rate: int) -> None:
    import numpy as np

    pcm = (np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m annai.kokoro")
    ap.add_argument("--engine", choices=("onnx", "torch"), required=True)
    ap.add_argument("--voice", required=True)
    ap.add_argument("--model-dir", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)
    text = sys.stdin.buffer.read().decode("utf-8").strip()
    if not text:
        _fail("no text on stdin")
    if args.voice[:1] not in LANG_ONNX:
        _fail(f"unknown voice {args.voice!r}")
    run = _onnx if args.engine == "onnx" else _torch
    try:
        samples, rate = run(text, args.voice, args.model_dir)
    except SystemExit:
        raise
    except Exception as e:  # one line on stderr, whatever the engine raised
        _fail(f"{type(e).__name__}: {e}".splitlines()[0])
    _write(args.out, samples, rate)
    return 0


if __name__ == "__main__":
    sys.exit(main())
