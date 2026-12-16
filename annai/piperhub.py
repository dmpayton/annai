"""PiperHub (piperhub.org) voices: ``hub:<slug>``.

PiperHub has no API. Its site is generated from a JSON catalog kept in its GitHub repo
(``fox3000foxy/piper-bank``, ``src/data/models.json``), which is also what the ``pipertts``
npm library reads; annai reads that file rather than scraping the HTML pages. Each entry
names a Hugging Face repo and the paths of its ``.onnx`` and json (often ``config.json``),
plus a licence and a ``usable`` flag.

PiperHub publishes no checksums, so each file is checked against what Hugging Face says
about it: a HEAD of its ``resolve`` URL (redirects not followed) carries ``X-Linked-Etag``
(the sha256 of an LFS/xet file, or the git blob sha1 of a small file) and
``X-Linked-Size``; a plain 200 carries ``ETag`` and ``Content-Length`` instead. A file with
no such checksum is refused, as a piper voice without an md5 is. Files come only from
https://huggingface.co/ and the catalog only from raw.githubusercontent.com; downloads
follow redirects only to https. The catalog is cached as ``<voices dir>/hub/models.json``
for a day (any age offline). Remote text (licence, names, slugs) is ``clean``-ed before it
is printed or stored.

Not done: pipertts falls back to a community mirror repo on Hugging Face
(``fox3000foxy/piper-voices-collection``) when an author's repo loses its files; annai
does not, and reports the failure instead."""

import datetime
import difflib
import hashlib
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from email.message import Message
from pathlib import Path
from typing import Any, Callable

from annai.voices import (
    _AGENT, _FETCH_ERRORS, CHUNK, HUB, SLUG, Progress, VoiceError, _open, _why, clean,
    download_dir, fetch_file, offline,
)

CATALOG_URL = "https://raw.githubusercontent.com/fox3000foxy/piper-bank/main/src/data/models.json"
PAGE_URL = "https://piperhub.org/model/"
FILES_URL = "https://huggingface.co/"
MAX_CATALOG = 50_000_000  # bytes: models.json is ~2 MB; a larger answer is refused
CATALOG_TTL = 86400  # seconds a cached models.json is used before it is fetched again
_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_SHA1 = re.compile(r"[0-9a-f]{40}")


def page(slug: str) -> str:
    return f"https://piperhub.org/model/{slug}/"


def licence_warning(licence: str) -> str | None:
    """Why a licence needs a look before a video is published, or None."""
    if not licence.strip() or licence.strip().lower() == "not specified":
        return "PiperHub lists no licence for this voice"
    if re.search(r"\bNC\b|non[- ]?commercial", licence, re.IGNORECASE):
        return f"{licence} is non-commercial"
    if re.search(r"research|personal use", licence, re.IGNORECASE):
        return f"{licence} limits use to research or personal use"
    return None


# --- the catalog -----------------------------------------------------------------------------

def _entries(data: Any) -> list[dict[str, Any]] | None:
    if not isinstance(data, list):
        return None
    return [e for e in data if isinstance(e, dict) and isinstance(e.get("slug"), str)]


def _cached(cache: Path, max_age: float | None) -> list[dict[str, Any]] | None:
    try:
        if max_age is not None and time.time() - cache.stat().st_mtime > max_age:
            return None
        return _entries(json.loads(cache.read_text()))
    except (OSError, ValueError):
        return None


def fetch_catalog(cache: Path | None = None, fresh: bool = False,
                  note: Callable[[str], None] | None = None) -> list[dict[str, Any]]:
    """PiperHub's models.json: from ``cache`` when it is less than a day old (any age with
    ``ANNAI_OFFLINE``), else fetched and saved there. ``fresh`` always fetches. When the
    fetch fails, an older cached copy is used instead (said through ``note``)."""
    try:
        return _fetch_catalog(cache, fresh)
    except VoiceError:
        stale = _cached(cache, None) if cache is not None else None
        if stale is None:
            raise
        if note is not None:
            note(f"  (cannot reach PiperHub: using the cached PiperHub catalog, {cache})")
        return stale


def _fetch_catalog(cache: Path | None, fresh: bool) -> list[dict[str, Any]]:
    if cache is not None and not fresh:
        found = _cached(cache, None if offline() else CATALOG_TTL)
        if found is not None:
            return found
    if offline():
        raise VoiceError("ANNAI_OFFLINE is set and no PiperHub catalog is cached")
    try:
        with _open(CATALOG_URL) as response:
            raw = response.read(MAX_CATALOG + 1)
        if len(raw) > MAX_CATALOG:
            raise VoiceError(f"cannot fetch {CATALOG_URL}: larger than {MAX_CATALOG} bytes")
        entries = _entries(json.loads(raw))
    except _FETCH_ERRORS as exc:
        raise VoiceError(f"cannot fetch {CATALOG_URL}: {_why(exc)}") from None
    if entries is None:
        raise VoiceError(f"cannot fetch {CATALOG_URL}: not a PiperHub catalog")
    if cache is not None:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            _write_bytes(cache, raw)
        except (OSError, VoiceError):
            pass  # a cache that cannot be written only costs a fetch next time
    return entries


def _file_url(slug: str, repo: Any, rel: Any) -> str:
    """The https://huggingface.co URL of one of a voice's files (``rel`` relative to
    ``repo``, or already a full URL there)."""
    if not isinstance(rel, str) or not rel:
        raise VoiceError(f"hub:{slug}: the catalog names no file")
    if "://" in rel:
        if clean(rel) != rel or not rel.isascii():
            raise VoiceError(f"hub:{slug}: bad file URL in the catalog: {clean(rel)!r}")
        if not rel.startswith(FILES_URL):
            raise VoiceError(f"hub:{slug}: {clean(rel)} is not on Hugging Face ({FILES_URL})")
        return rel
    parts = rel.split("/")
    if rel.startswith("/") or any(p in ("", ".", "..") for p in parts):
        raise VoiceError(f"hub:{slug}: bad file path in the catalog: {rel!r}")
    if not isinstance(repo, str) or not _REPO.fullmatch(repo) or ".." in repo:
        raise VoiceError(f"hub:{slug}: bad Hugging Face repo in the catalog: {repo!r}")
    return f"{FILES_URL}{repo}/resolve/main/{urllib.parse.quote(rel)}"


# --- integrity: what Hugging Face says about a file ------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # the redirect itself carries X-Linked-Etag/-Size


_HEAD = urllib.request.build_opener(_NoRedirect)


def _head(url: str) -> tuple[int, Message]:
    request = urllib.request.Request(url, method="HEAD", headers=_AGENT)
    try:
        with _HEAD.open(request, timeout=60) as response:
            return response.status, response.headers
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            return exc.code, exc.headers
        raise


@dataclass(frozen=True)
class Checksum:
    kind: str  # "sha256" (an LFS/xet file) or "sha1" (a git blob: a small file)
    digest: str
    size: int | None


def checksum(url: str) -> Checksum:
    """Hugging Face's checksum and size for ``url``, from a HEAD; VoiceError if it gives
    none (a weak ETag is no checksum)."""
    shown = clean(url)
    try:
        status, headers = _head(url)
    except _FETCH_ERRORS as exc:
        raise VoiceError(f"cannot fetch {shown}: {_why(exc)}") from None
    etag, size = headers.get("X-Linked-Etag"), headers.get("X-Linked-Size")
    if etag is None and status == 200:
        etag, size = headers.get("ETag"), headers.get("Content-Length")
    tag = (etag or "").strip()
    digest = tag.strip('"').lower()
    if tag.startswith("W/"):
        digest = ""
    if _SHA256.fullmatch(digest):
        kind = "sha256"
    elif _SHA1.fullmatch(digest):
        kind = "sha1"
    elif 300 <= status < 400 and headers.get("Location"):
        raise VoiceError(f"{shown}: redirects to {clean(headers.get('Location'))} without a "
                         f"checksum (moved or renamed on Hugging Face?); not downloading it")
    else:
        raise VoiceError(f"{shown}: Hugging Face gives no checksum for it (no X-Linked-Etag or "
                         f"ETag), so it cannot be verified; not downloading it")
    try:
        number = int(size) if size is not None else None
    except ValueError:
        number = None
    if number is None or number < 0:
        raise VoiceError(f"{shown}: Hugging Face gives no size for it (no X-Linked-Size or "
                         f"Content-Length), so it cannot be verified; not downloading it")
    return Checksum(kind, digest, number)


def _digests(path: Path) -> tuple[str, str]:
    """(sha256, git blob sha1) of a file."""
    sha256 = hashlib.sha256()
    sha1 = hashlib.sha1(b"blob %d\0" % path.stat().st_size)
    with path.open("rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            sha256.update(block)
            sha1.update(block)
    return sha256.hexdigest(), sha1.hexdigest()


def _matches(path: Path, want: Checksum) -> bool:
    try:
        sha256, sha1 = _digests(path)
    except OSError as exc:
        raise VoiceError(f"cannot read {path}: {exc.strerror or exc}") from None
    return (sha256 if want.kind == "sha256" else sha1) == want.digest


def _check(name: str, want: Checksum) -> Callable[[Path], str]:
    def check(part: Path) -> str:
        sha256, sha1 = _digests(part)
        got = sha256 if want.kind == "sha256" else sha1
        if got != want.digest:
            raise VoiceError(f"{name}: {want.kind} mismatch (got {got}, want {want.digest})")
        return f"{want.kind} ok"
    return check


# --- plan and download -----------------------------------------------------------------------

@dataclass(frozen=True)
class Plan:
    slug: str
    entry: dict[str, Any]
    files: tuple[tuple[str, str, Checksum], ...]  # (kind "onnx"/"json", url, checksum)

    @property
    def licence(self) -> str:
        return clean(self.entry.get("license")).strip() or "not specified"


def plan(slugs: list[str], note: Callable[[str], None] | None = None) -> list[Plan]:
    """Each slug's catalog entry, file URLs and Hugging Face checksums, all checked before
    anything is written."""
    if not slugs:
        return []
    cache = download_dir() / HUB / "models.json"
    catalog = {e["slug"]: e for e in fetch_catalog(cache, note=note)}
    if any(slug not in catalog for slug in slugs) and not offline():
        catalog = {e["slug"]: e for e in fetch_catalog(cache, fresh=True, note=note)}
    plans = []
    for slug in slugs:
        entry = catalog.get(slug)
        if entry is None:
            close = difflib.get_close_matches(slug, list(catalog), n=5, cutoff=0.6)
            hint = f"; did you mean {', '.join(clean(c) for c in close)}?" if close else ""
            raise VoiceError(f"unknown PiperHub voice {slug!r}{hint} (browse: {PAGE_URL})")
        if entry.get("usable") is False or entry.get("piperPlus") is True:
            why = ("piper-plus format, needs a forked piper" if entry.get("piperPlus") is True
                   else "its files are known to be broken")
            raise VoiceError(f"hub:{slug} is flagged unusable on PiperHub ({why}): {page(slug)}")
        urls = [(kind, _file_url(slug, entry.get("repo"), entry.get(kind)))
                for kind in ("onnx", "json")]
        plans.append(Plan(slug, entry, tuple((k, u, checksum(u)) for k, u in urls)))
    return plans


def _write_json(dest: Path, data: dict[str, Any]) -> None:
    _write_bytes(dest, (json.dumps(data, indent=2) + "\n").encode())


def _write_bytes(dest: Path, data: bytes) -> None:
    """``data`` to ``dest`` through a temp file beside it (never a half-written file)."""
    try:
        fd, name = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".part")
    except OSError as exc:
        raise VoiceError(f"cannot write {dest}: {exc.strerror or exc}") from None
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(name, dest)
    except OSError as exc:
        raise VoiceError(f"cannot write {dest}: {exc.strerror or exc}") from None
    finally:
        Path(name).unlink(missing_ok=True)


def get(plans: list[Plan], dest_dir: Path, out: Progress, hint: bool = True) -> list[Path]:
    """Download planned hub voices into ``dest_dir`` as ``<slug>.onnx`` and
    ``<slug>.onnx.json`` (the model first: a voice is found only once both are there), then
    ``<slug>.source.json`` (page, file URLs, sha256s, licence, date). A file already there
    with the right checksum is kept. Prints the licence, with a warning when it is missing
    or non-commercial. Returns the ``.onnx`` paths."""
    got = []
    for p in plans:
        out.line(f"hub:{p.slug} -> {dest_dir}")
        out.line(f"  licence: {p.licence}  ({page(p.slug)})")
        warning = licence_warning(p.licence)
        if warning:
            out.line(f"  warning: {warning}; check its terms before you publish a video "
                     f"made with it")
        files: dict[str, dict[str, Any]] = {}
        for kind, url, want in p.files:
            dest = dest_dir / f"{p.slug}.onnx{'.json' if kind == 'json' else ''}"
            if dest.is_file() and _matches(dest, want):
                out.line(f"  {dest.name}  already present")
            else:
                fetch_file(url, dest, want.size, _check(dest.name, want), out)
            try:
                digest = _digests(dest)[0]
            except OSError as exc:
                raise VoiceError(f"cannot read {dest}: {exc.strerror or exc}") from None
            files[kind] = {"url": clean(url, 2000), "sha256": digest, "size": dest.stat().st_size}
            if kind == "onnx":
                got.append(dest)
        _write_json(dest_dir / f"{p.slug}.source.json", {
            "slug": p.slug, "name": clean(p.entry.get("name")), "page": page(p.slug),
            "repo": clean(p.entry.get("repo")), "files": files, "license": p.licence,
            "lang": clean(p.entry.get("lang"), 20), "quality": clean(p.entry.get("quality"), 20),
            "speakers": p.entry.get("voices") if isinstance(p.entry.get("voices"), int) else None,
            "fetched": datetime.date.today().isoformat()})
        if hint:
            out.line(f"  use it with  audio.tts: hub:{p.slug}")
    return got


def source(onnx: Path) -> dict[str, Any]:
    """A hub voice's ``<slug>.source.json`` (empty when missing or unreadable)."""
    try:
        data = json.loads(onnx.with_name(onnx.name[:-len(".onnx")] + ".source.json").read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
