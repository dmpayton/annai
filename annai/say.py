"""``audio.say``: how a word is spoken. A plain value respells the word for any engine; a value
between slashes is exact IPA phonemes, which only the Kokoro engines read (the runner takes
them in misaki's link form, ``[Visalia](/vaɪˈsɛɪljə/)``). The caption on screen never changes."""

import re

SayMap = tuple[tuple[str, str], ...]  # (word, spoken form), sorted by word: hashable and stable


def is_phonemes(value: str) -> bool:
    """``/…/``: slashes around at least one character."""
    return len(value) >= 3 and value.startswith("/") and value.endswith("/")


def respell(text: str, entries: SayMap) -> str:
    """``text`` with each whole-word occurrence of a key replaced, case-sensitively, longest
    key first, in one pass (a replacement is never replaced again)."""
    if not entries:
        return text
    spoken = dict(entries)
    keys = sorted(spoken, key=lambda k: (-len(k), k))
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(k) for k in keys) + r")(?!\w)")

    def swap(m: re.Match) -> str:
        value = spoken[m.group(0)]
        return f"[{m.group(0)}]({value})" if is_phonemes(value) else value

    return pattern.sub(swap, text)
