"""IMAP veya yerel EML özetleri ve yalnızca yerel taslak."""
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from html.parser import HTMLParser
import imaplib
import os
from pathlib import Path
import re
import ssl


class _Body(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in {"style", "script", "head"}:
            self.hidden = True

    def handle_endtag(self, tag):
        if tag in {"style", "script", "head"}:
            self.hidden = False

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _summary(raw):
    mail = BytesParser(policy=policy.default).parsebytes(raw)
    part = mail.get_body(preferencelist=("plain", "html"))
    body = ""
    if part:
        payload = part.get_payload(decode=True) or b""
        body = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        if part.get_content_type() == "text/html":
            parser = _Body()
            parser.feed(body)
            body = " ".join(parser.parts)
    body = " ".join(line.strip() for line in body.splitlines() if not line.startswith(">"))
    summary = " ".join(re.split(r"(?<=[.!?])\s+", " ".join(body.split()))[:2])
    sender = str(mail.get("From", "Gönderen yok"))[:100]
    subject = str(mail.get("Subject", "Konusuz"))[:130]
    return f"{sender} • {subject}\n{summary[:280] or 'Okunabilir önizleme yok.'}"


def _inbox(limit):
    host, user, password = (os.getenv("ZYROS_IMAP_" + key) for key in ("HOST", "USER", "PASSWORD"))
    if not (host and user and password):
        return "HATA: ZYROS_IMAP_HOST, ZYROS_IMAP_USER ve ZYROS_IMAP_PASSWORD gerekli. Yerel EML için path verin."
    rows = []
    with imaplib.IMAP4_SSL(host, ssl_context=ssl.create_default_context(), timeout=12) as box:
        box.login(user, password)
        status, data = box.select("INBOX", readonly=True)
        if status != "OK":
            return "HATA: Gelen kutusu açılamadı."
        count = int(data[0])
        for n in range(count, max(0, count - limit), -1):
            status, items = box.fetch(str(n), "(BODY.PEEK[]<0.65536>)")
            if status != "OK":
                return "HATA: İletiler alınamadı."
            rows.extend(_summary(item[1]) for item in items if isinstance(item, tuple))
    return "\n\n".join(rows) or "Gelen kutusu boş."


def run(action: str = "", path: str = "", limit: int = 5, to: str = "",
        subject: str = "", body: str = "", destination: str = "") -> str:
    try:
        if action == "inbox":
            if not path:
                return _inbox(max(1, min(12, int(limit))))
            source = Path(path).expanduser()
            if source.suffix.lower() != ".eml" or not source.is_file():
                return "HATA: Geçerli bir .eml seçin."
            with source.open("rb") as file:
                return _summary(file.read(65536))
        if action != "draft" or not body.strip() or not subject.strip():
            return "HATA: inbox veya konu ve içerik ile draft seçin."
        out = Path(destination).expanduser()
        if out.suffix.lower() != ".eml" or out.exists():
            return "HATA: Taslak için yeni bir .eml hedefi seçin."
        msg = EmailMessage(policy=policy.SMTP)
        msg["X-Unsent"] = "1"
        msg["Subject"] = subject
        if to:
            msg["To"] = to
        msg.set_content(body)
        data = msg.as_bytes()
        with out.open("xb") as file:
            file.write(data)
        return f"Yerel taslak kaydedildi • {out}. E-posta gönderilmedi."
    except Exception as exc:
        return f"HATA: E-posta işlemi tamamlanamadı ({type(exc).__name__})."
