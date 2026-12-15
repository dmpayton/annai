"""annai.mail: reading .eml stills and the email header of a scene."""

import base64
import struct
import zlib
from email.message import EmailMessage
from email.policy import SMTP

import pytest
import yaml

from annai.mail import MailError, email_view, read_eml
from annai.models import load_scenario


def _png(rgb=(0, 200, 0)) -> bytes:
    """A 1x1 PNG of ``rgb``."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(
            ">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"\x00" + bytes(rgb)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


PNG_1x1 = _png()
_names = iter(range(10_000))


def eml(tmp_path, *, html=None, plain=None, subject=None, sender=None, to=None, date=None,
        related=None, attachment=None, attachment_only=False):
    """Write an .eml built with EmailMessage; return its path."""
    msg = EmailMessage()
    for key, value in (("From", sender), ("To", to), ("Subject", subject), ("Date", date)):
        if value is not None:
            msg[key] = value
    if attachment_only:
        msg.add_attachment(b"%PDF-1.4", maintype="application", subtype="pdf",
                           filename="bill.pdf")
    else:
        if plain is not None:
            msg.set_content(plain)
        if html is not None:
            if plain is None:
                msg.set_content(html, subtype="html")
            else:
                msg.add_alternative(html, subtype="html")
        if related:
            body = msg.get_body(("html",))
            for cid, data in related.items():
                body.add_related(data, maintype="image", subtype="png", cid=f"<{cid}>")
        if attachment is not None:
            msg.add_attachment(attachment[0], subtype="html", filename=attachment[1])
    path = tmp_path / f"m{next(_names)}.eml"
    path.write_bytes(msg.as_bytes(policy=SMTP))
    return path


def test_read_eml_html_part_and_headers(tmp_path):
    headers, body = read_eml(eml(tmp_path, html="<p>Hi</p>", plain="Hi", subject="Overdue",
                                 sender="Taskboard <n@t.app>", to="sam@x.org",
                                 date="Mon, 14 Dec 2026 08:02:00 +0000"))
    assert body.count("<p>Hi</p>") == 1
    assert headers == {"from": "Taskboard <n@t.app>", "to": "sam@x.org", "subject": "Overdue",
                       "date": "Mon, 14 Dec 2026 08:02:00 +0000"}


def test_read_eml_only_present_headers_and_encoded_words(tmp_path):
    path = tmp_path / "w.eml"
    path.write_bytes(b"Subject: =?utf-8?q?Caf=C3=A9_<b>?=\r\n\r\nhello\r\n")
    headers, _ = read_eml(path)
    assert headers == {"subject": "Café <b>"}


def test_read_eml_plain_text_is_escaped_and_wrapped(tmp_path):
    _, body = read_eml(eml(tmp_path, plain="a < b\nline 2"))
    assert "a &lt; b\nline 2" in body and "white-space:pre-wrap" in body
    assert body == (
        '<!doctype html><meta charset="utf-8"><body style="margin:0;padding:16px;'
        'font:16px/1.5 system-ui,sans-serif"><pre style="white-space:pre-wrap;font:inherit;'
        'margin:0">a &lt; b\nline 2\n</pre></body>')


def test_read_eml_plain_text_cannot_inject_markup(tmp_path):
    _, body = read_eml(eml(tmp_path, plain="</pre><script>alert(1)</script>"))
    assert "<script>" not in body and "&lt;/pre&gt;&lt;script&gt;" in body


def test_read_eml_cid_images_become_data_uris(tmp_path):
    _, body = read_eml(eml(tmp_path, html='<img src="cid:logo1">', related={"logo1": PNG_1x1}))
    assert 'src="data:image/png;base64,' in body and "cid:" not in body
    assert base64.b64encode(PNG_1x1).decode() in body


def test_read_eml_unknown_cid_is_left_alone(tmp_path):
    _, body = read_eml(eml(tmp_path, html='<img src="cid:gone"><img src="CID:logo1">',
                           related={"logo1": PNG_1x1}))
    assert 'src="cid:gone"' in body and body.count("data:image/png;base64,") == 1


def test_read_eml_ignores_attachments(tmp_path):
    headers, body = read_eml(eml(tmp_path, html="<p>Body</p>", subject="S",
                                 attachment=("<p>Attached</p>", "a.html")))
    assert "<p>Body</p>" in body and "Attached" not in body
    assert headers == {"subject": "S"}


def test_read_eml_without_a_body_part(tmp_path):
    path = eml(tmp_path, attachment_only=True)
    with pytest.raises(MailError, match="no text/html or text/plain part") as e:
        read_eml(path)
    assert str(e.value) == f"{path.name}: no text/html or text/plain part"


def test_read_eml_unreadable_file_is_a_mail_error(tmp_path):
    with pytest.raises(MailError, match="gone.eml"):
        read_eml(tmp_path / "gone.eml")


def test_read_eml_unknown_charset_is_a_mail_error(tmp_path):
    path = tmp_path / "c.eml"
    path.write_bytes(b"Content-Type: text/plain; charset=x-nope\r\n\r\nhello\r\n")
    with pytest.raises(MailError, match="c.eml"):
        read_eml(path)


def test_read_eml_cid_mime_type_cannot_break_the_attribute(tmp_path):
    path = tmp_path / "t.eml"
    png = base64.b64encode(PNG_1x1).decode()
    path.write_bytes((
        'MIME-Version: 1.0\r\nContent-Type: multipart/related; boundary="b"\r\n\r\n'
        '--b\r\nContent-Type: text/html\r\n\r\n<img src="cid:x">\r\n'
        '--b\r\nContent-Type: image/png"onerror="x\r\nContent-ID: <x>\r\n'
        f'Content-Transfer-Encoding: base64\r\n\r\n{png}\r\n--b--\r\n').encode())
    _, body = read_eml(path)
    assert '"onerror' not in body and 'src="data:' in body


def _scenario(tmp_path, scene):
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump({"base_url": "http://x", "scenes": {"m": scene}}))
    return load_scenario(path)


def test_email_view_header_scene_keys_win(tmp_path):
    path = eml(tmp_path, plain="x", subject="A", sender="a@x.org",
               date="Mon, 14 Dec 2026 08:02:00 +0000")
    sc = _scenario(tmp_path, {"still": path.name, "email": {"subject": "B", "to": "t@x.org"}})
    assert email_view(sc, "m")[0] == {"from": "a@x.org", "subject": "B",
                                     "date": "Mon, 14 Dec 2026 08:02:00 +0000", "to": "t@x.org"}


def test_read_eml_keeps_an_informal_date_and_decodes_names(tmp_path):
    path = tmp_path / "d.eml"
    path.write_bytes(b"Date: Mon 8:02 AM\r\nFrom: =?utf-8?q?Jos=C3=A9?= <j@x.org>\r\n\r\nhi\r\n")
    assert read_eml(path)[0] == {"date": "Mon 8:02 AM", "from": "José <j@x.org>"}


def test_email_view_header_of_an_html_still_is_its_email_keys(tmp_path):
    (tmp_path / "m.html").write_text("<p>x</p>")
    sc = _scenario(tmp_path, {"still": "m.html", "email": {"subject": "B"}})
    assert email_view(sc, "m")[0] == {"subject": "B"}


def test_email_view_header_of_an_eml_without_email_keys(tmp_path):
    path = eml(tmp_path, plain="x", subject="A")
    sc = _scenario(tmp_path, {"still": path.name})
    assert email_view(sc, "m")[0] == {"subject": "A"}
