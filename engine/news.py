"""News and filings collection. Each item is normalised to:
{id, source, source_name, kind, headline, summary, url, symbols, published_at}
kind: company (can open a trade) | macro (context only)."""
import hashlib
import html
import re
import xml.etree.ElementTree as ET_XML
from datetime import timedelta
from email.utils import parsedate_to_datetime

from . import alpaca, config
from .util import http, log, iso, parse_iso, now_utc, load, save

TICKER_RE = re.compile(r"\((?:NYSE|NASDAQ|Nasdaq|NYSE American|NYSE Arca|NYSEAMERICAN|Cboe|CBOE)\s*[:：]\s*([A-Z]{1,5}(?:\.[A-Z])?)\)")
TAG_RE = re.compile(r"<[^>]+>")

# Words that usually mark a market-moving company event.
MATERIAL = [
    "earnings", "results", "revenue", "guidance", "outlook", "raises", "beats", "misses", "eps",
    "acquire", "acquisition", "merger", "to buy", "buyout", "takeover", "deal", "definitive agreement",
    "fda", "approval", "approves", "clearance", "phase 3", "phase iii", "trial", "data",
    "contract", "award", "partnership", "agreement", "collaboration", "licens",
    "upgrade", "downgrade", "price target", "initiates",
    "buyback", "repurchase", "dividend", "special dividend", "split",
    "offering", "bankruptcy", "chapter 11", "delist", "investigation", "recall", "lawsuit", "settlement",
    "ceo", "resign", "appoint", "layoff", "restructuring", "spin-off", "spinoff", "strategic alternatives",
    "record", "launch", "unveil", "s&p 500", "index inclusion",
]
SEC_ITEMS = {
    "1.01": "Entry into a material agreement", "1.02": "Termination of a material agreement",
    "1.03": "Bankruptcy", "2.01": "Completed acquisition or disposal", "2.02": "Results of operations",
    "2.05": "Exit or restructuring costs", "2.06": "Impairments", "3.01": "Delisting notice",
    "4.02": "Non-reliance on prior financials", "5.02": "Director/officer change",
    "7.01": "Regulation FD disclosure", "8.01": "Other events",
}


def _clean(s, n=600):
    s = html.unescape(TAG_RE.sub(" ", s or ""))
    return re.sub(r"\s+", " ", s).strip()[:n]


def _hid(*parts):
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def _rss(url, ua=None):
    text = http("GET", url, headers={"User-Agent": ua or "Mozilla/5.0 AnchorlinePilot/1.0",
                                     "Accept": "application/rss+xml, application/xml, text/xml"},
                raw=True, timeout=30)
    return ET_XML.fromstring(text.encode("utf-8"))


def _rss_date(s):
    try:
        return parsedate_to_datetime(s)
    except Exception:
        return parse_iso(s) if s else None


# ---- individual sources -----------------------------------------------------------------------
def from_alpaca(since):
    if not alpaca.configured():
        return []
    out = []
    for n in alpaca.news(iso(since), max_pages=10):
        syms = [s for s in n.get("symbols", []) if s and s.isascii() and len(s) <= 5]
        out.append({
            "id": f"alp-{n['id']}", "source": "benzinga", "source_name": "Benzinga (via Alpaca News)",
            "kind": "company", "headline": _clean(n.get("headline"), 300),
            "summary": _clean(n.get("summary"), 600), "url": n.get("url"),
            "symbols": syms, "published_at": n.get("created_at"),
        })
    return out


_CIK_MAP = None


def _cik_map():
    global _CIK_MAP
    if _CIK_MAP is None:
        cached = load("cache_cik.json", None)
        if not cached:
            raw = http("GET", "https://www.sec.gov/files/company_tickers.json",
                       headers={"User-Agent": config.SEC_USER_AGENT})
            cached = {str(v["cik_str"]).zfill(10): v["ticker"] for v in raw.values()}
            save("cache_cik.json", cached)
        _CIK_MAP = cached
    return _CIK_MAP


def from_sec(since):
    url = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&company=&dateb="
           "&owner=include&count=100&output=atom")
    root = _rss(url, ua=config.SEC_USER_AGENT)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    ciks = _cik_map()
    out = []
    for e in root.findall("a:entry", ns):
        title = e.findtext("a:title", "", ns)
        m = re.search(r"\((\d{10})\)", title)
        if not m or not title.startswith("8-K"):
            continue
        sym = ciks.get(m.group(1))
        if not sym:
            continue
        updated = parse_iso(e.findtext("a:updated", "", ns))
        if updated and updated < since:
            continue
        summary = _clean(e.findtext("a:summary", "", ns), 800)
        items = re.findall(r"Item (\d\.\d\d)", summary)
        described = "; ".join(f"Item {i} ({SEC_ITEMS.get(i, 'other')})" for i in items)
        link = e.find("a:link", ns)
        company = re.sub(r"^8-K - |\s*\(\d{10}\).*$", "", title)
        out.append({
            "id": "sec-" + _hid(title, e.findtext("a:id", "", ns)), "source": "sec_8k",
            "source_name": "SEC EDGAR 8-K filing", "kind": "company",
            "headline": f"{company} filed an 8-K: {described or 'current report'}",
            "summary": summary, "url": link.get("href") if link is not None else None,
            "symbols": [sym], "published_at": iso(updated) if updated else None,
        })
    return out


def sec_detail(index_url, limit=2500):
    """Text of the press-release exhibit (EX-99.x) or the main 8-K document of a filing."""
    try:
        page = http("GET", index_url, headers={"User-Agent": config.SEC_USER_AGENT}, raw=True, timeout=30)
    except Exception as e:
        log("sec index error", e)
        return ""
    docs = re.findall(r'href="(/Archives/edgar/data/[^"]+\.htm)"', page)
    docs = [d for d in docs if "index" not in d.lower()]
    pick = [d for d in docs if re.search(r"ex-?99|ex99|dex99", d.lower())] or docs[:1]
    if not pick:
        return ""
    try:
        doc = http("GET", "https://www.sec.gov" + pick[0], headers={"User-Agent": config.SEC_USER_AGENT},
                   raw=True, timeout=30)
    except Exception as e:
        log("sec doc error", e)
        return ""
    doc = re.sub(r"(?is)<(script|style).*?</\1>", " ", doc)
    return _clean(doc, limit)


def from_prnewswire(since):
    out = []
    for feed in ("https://www.prnewswire.com/rss/news-releases-list.rss",
                 "https://www.prnewswire.com/rss/financial-services-latest-news/financial-services-latest-news-list.rss"):
        try:
            root = _rss(feed)
        except Exception as e:
            log("prnewswire error", e)
            continue
        for it in root.iter("item"):
            desc = it.findtext("description", "")
            title = _clean(it.findtext("title", ""), 300)
            syms = sorted(set(TICKER_RE.findall(desc + " " + title)))
            if not syms:
                continue
            pub = _rss_date(it.findtext("pubDate", ""))
            if pub and pub < since:
                continue
            out.append({
                "id": "prn-" + _hid(it.findtext("link", ""), title), "source": "prnewswire",
                "source_name": "PR Newswire (company press release)", "kind": "company",
                "headline": title, "summary": _clean(desc, 600), "url": it.findtext("link"),
                "symbols": syms, "published_at": iso(pub) if pub else None,
            })
    return out


def from_macro(since):
    out = []
    feeds = [("fed", "Federal Reserve press releases", "https://www.federalreserve.gov/feeds/press_all.xml"),
             ("bls", "US Bureau of Labor Statistics", "https://www.bls.gov/feed/bls_latest.rss"),
             ("marketwatch", "MarketWatch top stories", "https://feeds.content.dowjones.io/public/rss/mw_topstories")]
    for sid, name, url in feeds:
        try:
            root = _rss(url)
        except Exception as e:
            log("macro feed error", sid, e)
            continue
        for it in list(root.iter("item"))[:15]:
            pub = _rss_date(it.findtext("pubDate", ""))
            if pub and pub < since - timedelta(hours=24):
                continue
            title = _clean(it.findtext("title", ""), 300)
            out.append({"id": f"{sid}-" + _hid(title), "source": sid, "source_name": name, "kind": "macro",
                        "headline": title, "summary": _clean(it.findtext("description", ""), 300),
                        "url": it.findtext("link"), "symbols": [],
                        "published_at": iso(pub) if pub else None})
    return out


def corroboration(symbol, company_hint=""):
    """Independent coverage of a ticker in the last day (Google News), for the model's context."""
    q = f"{symbol} stock {company_hint}".strip().replace(" ", "+")
    try:
        root = _rss(f"https://news.google.com/rss/search?q={q}+when:1d&hl=en-US&gl=US&ceid=US:en")
    except Exception as e:
        log("google news error", symbol, e)
        return []
    out = []
    for it in list(root.iter("item"))[:6]:
        src = it.find("source")
        out.append({"headline": _clean(it.findtext("title", ""), 200),
                    "publisher": src.text if src is not None else "",
                    "published_at": it.findtext("pubDate", "")})
    return out


# ---- collection ---------------------------------------------------------------------------------
def materiality_hint(item):
    text = (item["headline"] + " " + item.get("summary", "")).lower()
    hits = sum(1 for w in MATERIAL if w in text)
    if item["source"] == "sec_8k":
        hits += 2 if re.search(r"Item (1\.01|2\.01|2\.02|1\.03|3\.01|4\.02)", item["headline"]) else 0
    return hits


def collect(since):
    """All items published after `since`, newest first, not seen in an earlier run."""
    items, errors = [], []
    for fn in (from_alpaca, from_sec, from_prnewswire, from_macro):
        try:
            got = fn(since)
            log(f"news: {fn.__name__} -> {len(got)}")
            items.extend(got)
        except Exception as e:
            errors.append(f"{fn.__name__}: {e}")
            log("news source failed", fn.__name__, e)
    seen = load("seen_news.json", {})
    fresh = [i for i in items if i["id"] not in seen]
    cutoff = (now_utc() - timedelta(days=4)).isoformat()
    seen = {k: v for k, v in seen.items() if v > cutoff}
    for i in fresh:
        seen[i["id"]] = now_utc().isoformat()
    save("seen_news.json", seen)
    # Drop exact duplicate headlines across sources.
    uniq, keys = [], set()
    for i in fresh:
        k = (tuple(i["symbols"]), i["headline"].lower()[:80])
        if k in keys:
            continue
        keys.add(k)
        uniq.append(i)
    uniq.sort(key=lambda i: i.get("published_at") or "", reverse=True)
    return uniq, errors
