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
    """Is this email really from `sender`? Returns (ok, explanation).

    Mail from outside Google passes Gmail's front door (mx.google.com), which puts its verdict in the
    TOP Authentication-Results header. Only that one is trusted (a sender can add fake ones lower down).
    Mail between two accounts of the same Google Workspace domain never passes the front door and gets
    no verdict; it is accepted only when the sender shares the system mailbox's domain and every
    Received hop is a Google server."""
    domain = sender.split("@")[-1].lower()
    results = [r.lower() for r in (msg.get_all("Authentication-Results") or [])]
    google = [r for r in results if r.strip().startswith("mx.google.com")]
    if google:
        ar = google[0]
        if "dmarc=pass" in ar:
            return True, "dmarc=pass"
        if re.search(r"dkim=pass[^;]*header\.(i|d)=@?" + re.escape(domain), ar):
            return True, "dkim=pass"
        if re.search(r"spf=pass[^;]*smtp\.mailfrom=[^;\s]*@?" + re.escape(domain), ar):
            return True, "spf=pass"
        return False, "Gmail verdict did not pass: " + ar[:160]
    own_domain = (config.SYSTEM_EMAIL or "").split("@")[-1].lower()
    received = [r.lower() for r in (msg.get_all("Received") or [])]
    internal = bool(received) and all(
        ("google.com" in r) or re.search(r"by 2002:[0-9a-f:]+ with smtp id", r) for r in received)
    if domain == own_domain and internal:
        return True, "internal Google Workspace delivery within " + domain
    return False, "no Gmail verdict and not an internal Google delivery"


def fetch_new(seen_ids, trusted, since_days=7, limit=40):
    """Opens only messages FROM a trusted address (searched on the server). Mail from anyone else is
    never downloaded or read: only counted. Read-only, so nothing is marked as read."""
    if not (config.SYSTEM_EMAIL and config.GMAIL_APP_PASSWORD):
        return [], 0, "inbox not configured (SYSTEM_EMAIL / GMAIL_APP_PASSWORD)"
    out, others = [], 0
    try:
        import datetime as _dt
        m = imaplib.IMAP4_SSL("imap.gmail.com", 993)
        m.login(config.SYSTEM_EMAIL, config.GMAIL_APP_PASSWORD)
        m.select("INBOX", readonly=True)
        since = (_dt.date.today() - _dt.timedelta(days=since_days)).strftime("%d-%b-%Y")
        total = len(m.search(None, f'(SINCE "{since}")')[1][0].split())
        mine = 0
        for addr in trusted:
            ids = m.search(None, f'(SINCE "{since}" FROM "{addr}")')[1][0].split()[-limit:]
            mine += len(ids)
            for num in ids:
                hdr = m.fetch(num, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID FROM)])")[1][0][1]
                h = email.message_from_bytes(hdr)
                mid = h.get("Message-ID") or f"num-{num.decode()}"
                if mid in seen_ids:
                    continue
                _, from_addr = parseaddr(h.get("From", ""))
                if from_addr.lower() != addr:  # server search is substring; require an exact match
                    continue
                msg = email.message_from_bytes(m.fetch(num, "(BODY.PEEK[])")[1][0][1])
                ok, ar = authenticated(msg, from_addr.lower())
                name, _ = parseaddr(msg.get("From", ""))
                out.append({"message_id": mid, "from": from_addr.lower(), "from_name": _dec(name),
                            "subject": _dec(msg.get("Subject")), "date": msg.get("Date"),
                            "body": _strip_quoted(_body(msg))[:6000], "authenticated": ok, "auth_results": ar})
        others = max(0, total - mine)
        m.logout()
        return out, others, ""
    except Exception as e:
        log("imap error", e)
        return out, others, f"inbox error: {e}"
