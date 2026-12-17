"""Kokoro voices: the voice list, language maps and model-file table. No third-party imports
(``annai.voices`` and ``annai status`` use it without either Kokoro engine installed)."""

import difflib
from dataclasses import dataclass
from pathlib import Path

ENGINE_MODULE: dict[str, str] = {"kokoro": "kokoro_onnx", "kokoro-torch": "kokoro"}
# annai is installed from a checkout, so the extra is added by reinstalling it
INSTALL: dict[str, str] = {e: (f"install annai with the {e} extra (from a checkout: uv tool "
                               f"install --reinstall '.[{e}]' --with-executables-from playwright)")
                           for e in ENGINE_MODULE}

# The 54 Kokoro v1.0 voices: the keys of voices-v1.0.bin and the voices/ folder of
# hexgrad/Kokoro-82M agree. The first letter is the language, the second the gender.
VOICES: tuple[str, ...] = (
    "af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica", "af_kore", "af_nicole",
    "af_nova", "af_river", "af_sarah", "af_sky",
    "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_michael", "am_onyx",
    "am_puck", "am_santa",
    "bf_alice", "bf_emma", "bf_isabella", "bf_lily",
    "bm_daniel", "bm_fable", "bm_george", "bm_lewis",
    "ef_dora", "em_alex", "em_santa",
    "ff_siwis",
    "hf_alpha", "hf_beta", "hm_omega", "hm_psi",
    "if_sara", "im_nicola",
    "jf_alpha", "jf_gongitsune", "jf_nezumi", "jf_tebukuro", "jm_kumo",
    "pf_dora", "pm_alex", "pm_santa",
    "zf_xiaobei", "zf_xiaoni", "zf_xiaoxiao", "zf_xiaoyi",
    "zm_yunjian", "zm_yunxi", "zm_yunxia", "zm_yunyang",
)

# espeak codes kokoro-onnx takes; key = the voice's first letter
LANG_ONNX: dict[str, str] = {"a": "en-us", "b": "en-gb", "e": "es-419", "f": "fr-fr", "h": "hi",
                             "i": "it", "j": "ja", "p": "pt-br", "z": "cmn"}
LANG_NAME: dict[str, str] = {"a": "American English", "b": "British English", "e": "Spanish",
                             "f": "French", "h": "Hindi", "i": "Italian", "j": "Japanese",
                             "p": "Brazilian Portuguese", "z": "Mandarin"}


@dataclass(frozen=True)
class ModelFile:
    name: str  # the path under the engine's model dir
    url: str
    size: int | None
    sha256: str | None


ONNX_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
# hexgrad/Kokoro-82M at a pinned commit: the files cannot change under the pin.
TORCH_COMMIT = "f3ff3571791e39611d31c381e3a41a3af07b4987"
TORCH_URL = f"https://huggingface.co/hexgrad/Kokoro-82M/resolve/{TORCH_COMMIT}/"

# sha256s of the real files, hashed 2026-12-17. config.json is a plain git file (no sha256
# published beside it): checked by size only. The 54 voices/<name>.pt are accepted when the
# download completes, since the pinned commit makes them immutable.
MODEL_FILES: dict[str, tuple[ModelFile, ...]] = {
    "kokoro": (
        ModelFile("kokoro-v1.0.onnx", ONNX_URL + "kokoro-v1.0.onnx", 325532387,
                  "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"),
        ModelFile("voices-v1.0.bin", ONNX_URL + "voices-v1.0.bin", 28214398,
                  "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d")),
    "kokoro-torch": (
        ModelFile("config.json", TORCH_URL + "config.json", 2351, None),
        ModelFile("kokoro-v1_0.pth", TORCH_URL + "kokoro-v1_0.pth", 327212226,
                  "496dba118d1a58f5f3db2efc88dbdc216e0483fc89fe6e47ee1f2c53f18ad1e4")),
}


def download_files(engine: str) -> tuple[ModelFile, ...]:
    """Everything ``annai voices --get <engine>`` fetches: ``MODEL_FILES``, and for torch
    all the voices (``voices/<name>.pt``)."""
    if engine != "kokoro-torch":
        return MODEL_FILES[engine]
    return MODEL_FILES[engine] + tuple(
        ModelFile(f"voices/{v}.pt", f"{TORCH_URL}voices/{v}.pt", None, None) for v in VOICES)


def model_dir(engine: str, root: Path) -> Path:
    return root / engine


def close_voices(name: str) -> list[str]:
    return difflib.get_close_matches(name, VOICES, n=5)


def voice_file(engine: str, voice: str) -> str | None:
    """The per-voice file ``engine`` needs beside ``MODEL_FILES`` (torch only)."""
    return f"voices/{voice}.pt" if engine == "kokoro-torch" else None


def required(engine: str, voice: str) -> list[str]:
    """File names (under the model dir) a ``engine:voice`` preset needs."""
    names = [f.name for f in MODEL_FILES[engine]]
    extra = voice_file(engine, voice)
    return names + [extra] if extra else names


def find_model(engine: str, voice: str, dirs: list[Path]) -> Path | None:
    """The first ``<dir>/<engine>`` holding every file the preset needs."""
    for root in dirs:
        here = model_dir(engine, root)
        if all((here / name).is_file() for name in required(engine, voice)):
            return here
    return None


def sizes(engine: str, voice: str, here: Path) -> str:
    """The needed files' byte sizes joined with ``,`` (-1 for an unreadable one): a cheap
    fingerprint of the model files, never a path."""
    out = []
    for name in required(engine, voice):
        try:
            out.append(str((here / name).stat().st_size))
        except OSError:
            out.append("-1")
    return ",".join(out)
