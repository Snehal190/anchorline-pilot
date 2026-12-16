"""Email out (Gmail SMTP, falling back to Resend) and in (Gmail IMAP)."""
import email
import imaplib
import re
import smtplib
import ssl
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import parseaddr, make_msgid

from . import config
from .util import http, log, mask_email


def send(to, subject, html_body, text_body, reply_to_msg=None):
    """Returns (ok, channel, detail)."""
    to = [to] if isinstance(to, str) else list(to)
    if config.DRY_RUN:
        log("DRY RUN email to", [mask_email(x) for x in to], subject)
        return True, "dry_run", ""
    errors = []
    if config.SYSTEM_EMAIL and config.GMAIL_APP_PASSWORD:
        try:
            msg = EmailMessage()
            msg["From"] = f"Anchorline Pilot <{config.SYSTEM_EMAIL}>"
            msg["To"] = ", ".join(to)
            msg["Subject"] = subject
            msg["Message-ID"] = make_msgid(domain="anchorline.pilot")
            if reply_to_msg:
                msg["In-Reply-To"] = reply_to_msg
                msg["References"] = reply_to_msg
            msg.set_content(text_body)
            msg.add_alternative(html_body, subtype="html")
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=40) as s:
                s.login(config.SYSTEM_EMAIL, config.GMAIL_APP_PASSWORD)
                s.send_message(msg)
            return True, "gmail", msg["Message-ID"]
        except Exception as e:
            errors.append(f"gmail: {e}")
            log("gmail send failed", e)
    if config.RESEND_API_KEY:
        try:
            body = {"from": config.RESEND_FROM, "to": to, "subject": subject, "html": html_body, "text": text_body}
            if config.SYSTEM_EMAIL:
                body["reply_to"] = config.SYSTEM_EMAIL
            if reply_to_msg:
                body["headers"] = {"In-Reply-To": reply_to_msg, "References": reply_to_msg}
            r = http("POST", "https://api.resend.com/emails",
                     headers={"Authorization": f"Bearer {config.RESEND_API_KEY}"}, body=body, retries=1)
            return True, "resend", (r or {}).get("id", "")
        except Exception as e:
            errors.append(f"resend: {e}")
            log("resend send failed", e)
    return False, "none", "; ".join(errors) or "no email channel configured"


def _dec(v):
    try:
        return str(make_header(decode_header(v or "")))
    except Exception:
        return v or ""


def _body(msg):
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(part.get("Content-Disposition")):
                return part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                h = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
                return re.sub(r"<[^>]+>", " ", h)
        return ""
    return msg.get_payload(decode=True).decode(msg.get_content_charset() or "utf-8", "replace")


def _strip_quoted(text):
    """Drop the quoted thread below a reply so old text isn't re-read as new instructions."""
    out = []
    for line in text.splitlines():
        if re.match(r"^\s*On .+wrote:\s*$", line) or line.startswith(">"):
            break
        out.append(line)
    return "\n".join(out).strip()


def authenticated(msg, sender):
    """Gmail stamps Authentication-Results. Accept only DMARC pass, or DKIM and SPF pass for the sender's domain."""
    domain = sender.split("@")[-1].lower()
    ar = " ".join(msg.get_all("Authentication-Results") or []).lower()
    if "dmarc=pass" in ar:
        return True
    return f"dkim=pass header.i=@{domain}" in ar and "spf=pass" in ar


def fetch_new(seen_ids, limit=30):
    """Messages in the system inbox from the last 7 days not processed before."""
    if not (config.SYSTEM_EMAIL and config.GMAIL_APP_PASSWORD):
        return [], "inbox not configured (SYSTEM_EMAIL / GMAIL_APP_PASSWORD)"
    out = []
    try:
        m = imaplib.IMAP4_SSL("imap.gmail.com", 993)
        m.login(config.SYSTEM_EMAIL, config.GMAIL_APP_PASSWORD)
        m.select("INBOX", readonly=True)
        import datetime as _dt
        since = (_dt.date.today() - _dt.timedelta(days=7)).strftime("%d-%b-%Y")
        typ, data = m.search(None, f'(SINCE "{since}")')
        ids = data[0].split()[-limit:]
        for num in ids:
            typ, msgdata = m.fetch(num, "(RFC822)")
            msg = email.message_from_bytes(msgdata[0][1])
            mid = msg.get("Message-ID") or f"num-{num.decode()}"
            if mid in seen_ids:
                continue
            name, addr = parseaddr(msg.get("From", ""))
            addr = addr.lower()
            if addr == (config.SYSTEM_EMAIL or "").lower():
                continue
            out.append({
                "message_id": mid, "from": addr, "from_name": _dec(name), "subject": _dec(msg.get("Subject")),
                "date": msg.get("Date"), "body": _strip_quoted(_body(msg))[:6000],
                "authenticated": authenticated(msg, addr),
            })
        m.logout()
        return out, ""
    except Exception as e:
        log("imap error", e)
        return out, f"inbox error: {e}"
