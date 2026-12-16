"""How far to trust each news source, and how that changes after each closed trade.

Each source has a Beta(a, b) belief about "a trade from this source beats the S&P 500".
Prior strength is 10 pseudo-trades centred on the source's starting trust, so one trade
cannot swing it far. After a trade closes: a win adds to a, a loss adds to b, weighted by the
size of the excess return (0.5 to 1.5; a 3% miss counts as one full trade), so a source that
keeps leading us wrong steadily loses weight.
Trust = a / (a + b)."""
from .util import load, save, now_utc, iso

PRIOR_STRENGTH = 10.0
PRIORS = {
    "sec_8k": ("SEC EDGAR 8-K filing", "Regulator filing (primary)", 0.65),
    "prnewswire": ("PR Newswire", "Company press release (primary)", 0.55),
    "benzinga": ("Benzinga via Alpaca News", "Financial newswire (secondary)", 0.55),
    "fed": ("Federal Reserve", "Macro (context only)", 0.70),
    "bls": ("US Bureau of Labor Statistics", "Macro (context only)", 0.70),
    "marketwatch": ("MarketWatch", "Market commentary (context only)", 0.45),
}
MIN_TRUST_TO_TRADE = 0.35


def table():
    t = load("sources.json", {})
    changed = False
    for sid, (name, kind, prior) in PRIORS.items():
        if sid not in t:
            t[sid] = {"name": name, "kind": kind, "prior": prior,
                      "a": prior * PRIOR_STRENGTH, "b": (1 - prior) * PRIOR_STRENGTH,
                      "trades": 0, "wins": 0, "losses": 0, "sum_alpha": 0.0, "history": []}
            changed = True
    if changed:
        save("sources.json", t)
    return t


def trust(sid, t=None):
    t = t or table()
    s = t.get(sid)
    if not s:
        return 0.5
    return s["a"] / (s["a"] + s["b"])


def learn(trade):
    """Update every source behind a closed trade. Returns a list of human-readable changes."""
    if trade.get("learned") or trade.get("alpha_pct") is None:
        return []
    t = table()
    alpha = float(trade["alpha_pct"])
    win = alpha > 0
    weight = max(0.5, min(1.5, abs(alpha) / 3.0))  # a 3% excess move counts as one full trade
    notes = []
    for sid in sorted(set(trade.get("sources") or [])):
        s = t.get(sid)
        if not s:
            continue
        before = s["a"] / (s["a"] + s["b"])
        if win:
            s["a"] += weight
            s["wins"] += 1
        else:
            s["b"] += weight
            s["losses"] += 1
        s["trades"] += 1
        s["sum_alpha"] = round(s["sum_alpha"] + alpha, 4)
        after = s["a"] / (s["a"] + s["b"])
        s["history"].append({"t": iso(now_utc()), "trade": trade["id"], "symbol": trade["symbol"],
                             "alpha_pct": round(alpha, 3), "trust_before": round(before, 4),
                             "trust_after": round(after, 4)})
        notes.append(f"{s['name']}: trust {before:.2f} -> {after:.2f} "
                     f"({'beat' if win else 'lagged'} the S&P 500 by {abs(alpha):.2f}% on {trade['symbol']})")
    save("sources.json", t)
    trade["learned"] = True
    trade["learning_notes"] = notes
    return notes


def rebuild(ledger):
    """Recompute every source from its prior by replaying all closed trades in order."""
    save("sources.json", {})
    for t in sorted([x for x in ledger if x["status"] == "closed"], key=lambda x: x.get("closed_at") or ""):
        t["learned"] = False
        learn(t)
