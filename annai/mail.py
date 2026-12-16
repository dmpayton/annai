"""Email stills: read an ``.eml`` file's header and body, and a scene's email header.

The body is untrusted HTML: it is rendered offline (``RenderJob.offline``), and nothing here
fetches anything. ``cid:`` images are taken from the message's own parts."""

import base64
import html
import re
from email import message_from_bytes
from email.message import EmailMessage
from email.policy import default
from pathlib import Path
from urllib.parse import unquote

from annai.models import EMAIL_KEYS, Scenario


class MailError(ValueError):
    pass


_PLAIN = ('<!doctype html><meta charset="utf-8"><body style="margin:0;padding:16px;'
          'font:16px/1.5 system-ui,sans-serif"><pre style="white-space:pre-wrap;font:inherit;'
          'margin:0">{}</pre></body>')
_CID = re.compile(r"cid:([^\s\"'<>()]+)", re.IGNORECASE)
_MIME = re.compile(r"[a-z0-9][a-z0-9.+-]*/[a-z0-9][a-z0-9.+-]*")


def _message(path: Path) -> EmailMessage:
    try:
        return message_from_bytes(path.read_bytes(), policy=default)
    except OSError as exc:
        raise MailError(f"{path.name}: {exc.strerror or exc}") from None


def _headers(msg: EmailMessage) -> dict[str, str]:
    """``from``, ``to``, ``subject``, ``date``: the ones the message has, decoded."""
    return {key: str(msg[key]) for key in EMAIL_KEYS if msg[key] is not None}


def _data_uri(part: EmailMessage) -> str:
    mime = part.get_content_type()
    if not _MIME.fullmatch(mime):  # it lands in an attribute: nothing but type/subtype
        mime = "application/octet-stream"
    data = part.get_payload(decode=True) or b""
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def read_eml(path: Path) -> tuple[dict[str, str], str]:
    """The ``.eml`` file's header (``from``, ``to``, ``subject``, ``date``: those present) and
    its body as an HTML page: the ``text/html`` part, else the ``text/plain`` part escaped in a
    ``pre-wrap`` block. ``cid:<id>`` references become ``data:`` URIs of the parts whose
    ``Content-ID`` is ``<id>`` (unknown ids are left: a broken image). Attachments are not
    shown. Raises MailError when the file cannot be read or has no body part."""
    msg = _message(path)
    try:
        headers = _headers(msg)
        part = msg.get_body(preferencelist=("html", "plain"))
        if part is None:
            raise MailError(f"{path.name}: no text/html or text/plain part")
        text = part.get_content()
        if part.get_content_subtype() != "html":
            plain = text.replace("\r\n", "\n").replace("\r", "\n")
            return headers, _PLAIN.format(html.escape(plain))
        images = {}
        for other in msg.walk():
            cid = other["Content-ID"]
            if other is part or other.is_multipart() or cid is None:
                continue
            images.setdefault(str(cid).strip().removeprefix("<").removesuffix(">"), other)

        def inline(m: re.Match) -> str:
            found = images.get(unquote(m.group(1)))
            return _data_uri(found) if found is not None else m.group(0)

        return headers, _CID.sub(inline, text)
    except MailError:
        raise
    except Exception as exc:  # a malformed message or an unknown charset
        raise MailError(f"{path.name}: cannot read the message: {exc}") from None


def email_view(sc: Scenario, scene: str) -> tuple[dict[str, str], str | None]:
    """What an email scene shows: its header (an ``.eml`` still's own, if any, then the
    scene's ``email:`` keys over it) and the ``.eml`` body as an HTML page (None for an HTML
    still, which renders from its file). The ``.eml`` is read once. Raises MailError."""
    s = sc.scenes[scene]
    own, body = ({}, None)
    if s.still is not None and s.still.suffix.lower() == ".eml":
        own, body = read_eml(s.still)
    return {**own, **(s.email or {})}, body
