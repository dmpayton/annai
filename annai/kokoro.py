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

from annai.kokoro_voices import INSTALL, LANG_ONNX, MODEL_FILES, VOICES

RATE = 24000
MARKUP = re.compile(r"\[([^\]]+)\]\(/([^/]+)/\)")
# longest first: misaki spells these IPA diphthongs and affricates as one symbol
_MISAKI = (("eɪ", "A"), ("aɪ", "I"), ("oʊ", "O"), ("aʊ", "W"), ("ɔɪ", "Y"),
           ("əʊ", "Q"), ("dʒ", "ʤ"), ("tʃ", "ʧ"))
_VOICELESS = "ptkfθ"  # a final sound after which a possessive 's is spoken s
_SIBILANT = "szʃʒʧʤ"  # ... and after which it is spoken ɪz
_POSSESSIVE = re.compile(r"^['’]s(?!\w)")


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


def possessive(ipa: str) -> str:
    """The spoken form of a possessive 's after the phonemes ``ipa``."""
    last = ipa.rstrip("ˈˌː ").removesuffix("ʲ")[-1:]
    if last in _SIBILANT:
        return "ɪz"
    return "s" if last in _VOICELESS else "z"


def onnx_phonemes(text: str, phonemize) -> str:
    """The phoneme string for ``text`` with markup: plain parts go through ``phonemize``, the
    given IPA is spliced in. A space joins two parts only where the text had whitespace there;
    punctuation attached to a phoneme word stays attached, and a following 's is spoken."""
    out = ""
    pending_space = False
    last_ipa = False
    for seg, is_ph in split_markup(text):
        if is_ph:
            if pending_space and out:
                out += " "
            out += seg.strip().replace("g", "ɡ")  # the vocabulary has U+0261, not ASCII g
            pending_space, last_ipa = False, True
            continue
        if last_ipa:
            m = _POSSESSIVE.match(seg)
            if m:
                out += possessive(out)
                seg = seg[m.end():]
        body = seg.strip()
        if body:
            if (pending_space or seg[:1].isspace()) and out:
                out += " "
            out += phonemize(body)
            pending_space = seg[-1:].isspace()
        else:
            pending_space = pending_space or bool(seg)
        last_ipa = False
    return out


def _fail(message: str) -> "None":
    print(f"annai.kokoro: {message}", file=sys.stderr)
    raise SystemExit(1)


def _onnx(text: str, voice: str, model_dir: Path):
    try:
        from kokoro_onnx import Kokoro
    except ImportError:
        _fail(f"kokoro-onnx is not installed: {INSTALL['kokoro']}")
    files = {f.name: model_dir / f.name for f in MODEL_FILES["kokoro"]}
    model = Kokoro(str(files["kokoro-v1.0.onnx"]), str(files["voices-v1.0.bin"]))
    lang = LANG_ONNX[voice[0]]
    segments = split_markup(text)
    if all(not is_ph for _, is_ph in segments):
        return model.create(text, voice=voice, speed=1.0, lang=lang)
    phonemes = onnx_phonemes(text, lambda part: model.tokenizer.phonemize(part, lang))
    return model.create(phonemes, voice=voice, speed=1.0, lang=lang, is_phonemes=True)


def _torch(text: str, voice: str, model_dir: Path):
    os.environ["HF_HUB_OFFLINE"] = "1"  # the runner never needs the hub: the files are local
    try:
        from kokoro import KModel, KPipeline
    except ImportError:
        _fail(f"kokoro is not installed: {INSTALL['kokoro-torch']}")
    import numpy as np

    text = MARKUP.sub(lambda m: f"[{m.group(1)}](/{ipa_to_misaki(m.group(2))}/)", text)
    import torch

    # eval(): KPipeline only does this for a model it builds itself; without it dropout is on
    model = KModel(repo_id="hexgrad/Kokoro-82M", config=str(model_dir / "config.json"),
                   model=str(model_dir / "kokoro-v1_0.pth")).eval()
    pipeline = KPipeline(lang_code=voice[0], repo_id="hexgrad/Kokoro-82M", model=model)
    with torch.inference_mode():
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
    try:
        text = sys.stdin.buffer.read().decode("utf-8").strip()
    except UnicodeDecodeError:
        _fail("the text on stdin is not UTF-8")
    if not text:
        _fail("no text on stdin")
    if args.voice not in VOICES:
        _fail(f"unknown voice {args.voice!r}")
    run = _onnx if args.engine == "onnx" else _torch
    try:
        samples, rate = run(text, args.voice, args.model_dir)
    except SystemExit:
        raise
    except Exception as e:  # one line on stderr, whatever the engine raised
        _fail(f"{type(e).__name__}: {e}".splitlines()[0])
    try:
        _write(args.out, samples, rate)
    except OSError as e:
        _fail(f"cannot write {args.out}: {e.strerror or e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
