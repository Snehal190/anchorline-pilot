"""Small shared helpers: HTTP, JSON files, time zones, logging. Standard library only."""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
DOCS = os.path.join(ROOT, "docs")

ET = ZoneInfo("America/New_York")
IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc

_LOG = []


def log(*parts):
    msg = " ".join(str(p) for p in parts)
    line = f"[{datetime.now(UTC).strftime('%H:%M:%S')}Z] {msg}"
    print(line, file=sys.stderr, flush=True)
    _LOG.append(line)


def run_log():
    return list(_LOG)


def now_utc():
    return datetime.now(UTC)


def now_et():
    return datetime.now(ET)


def iso(dt):
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s):
    if not s:
        return None
    s = s.replace("Z", "+00:00")
    # Alpaca sometimes returns nanoseconds; trim to microseconds.
    if "." in s:
        head, rest = s.split(".", 1)
        frac = "".join(ch for ch in rest if ch.isdigit())
        tz = rest[len(frac):]
        s = f"{head}.{frac[:6]}{tz}"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


class HttpError(Exception):
    def __init__(self, status, body, url):
        super().__init__(f"HTTP {status} for {url}: {body[:400]}")
        self.status = status
        self.body = body
        self.url = url


def http(method, url, headers=None, params=None, body=None, timeout=40, retries=2, raw=False):
    if params:
        q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None}, doseq=True)
        url = f"{url}{'&' if '?' in url else '?'}{q}"
    data = None
    hdrs = {"Accept": "application/json", "User-Agent": "AnchorlinePilot/1.0"}
    hdrs.update(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    last = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                content = r.read()
                if raw:
                    return content.decode("utf-8", "replace")
                if not content:
                    return None
                return json.loads(content)
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            last = HttpError(e.code, text, url.split("?")[0])
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 + attempt * 3)
                continue
            raise last
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
            if attempt < retries:
                time.sleep(2 + attempt * 3)
                continue
            raise
    raise last


def load(name, default):
    path = os.path.join(DATA, name)
    if not os.path.exists(path):
        return default
    with open(path) as f:
        return json.load(f)


def save(name, obj, folder=DATA):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=2, sort_keys=False, default=str)
    os.replace(tmp, path)


def money(x):
    if x is None:
        return "—"
    sign = "-" if x < 0 else ""
    return f"{sign}${abs(x):,.2f}"


def pct(x, digits=2):
    if x is None:
        return "—"
    return f"{x:+.{digits}f}%"


def mask_email(addr):
    """sn****@gmail.com: logs and the public dashboard never hold full addresses."""
    if not addr or "@" not in addr:
        return addr
    user, dom = addr.split("@", 1)
    return f"{user[:2]}{'*' * max(2, len(user) - 2)}@{dom}"
