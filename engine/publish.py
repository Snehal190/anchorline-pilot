"""Writes docs/data/dashboard.json, the single data file behind all three dashboard views."""
from . import alpaca, config, trust
from .util import DOCS, load, save, now_utc, iso, log, mask_email
import os


def portfolio_history():
    try:
        h = alpaca.get("/v2/account/portfolio/history", period="1W", timeframe="1H",
                       intraday_reporting="market_hours", pnl_reset="no_reset")
        pts = []
        for ts, eq in zip(h.get("timestamp") or [], h.get("equity") or []):
            if eq:
                pts.append({"t": ts, "equity": round(eq, 2)})
        return pts
    except Exception as e:
        log("portfolio history failed", e)
        return []


def build(ledger, account, rules, positions):
    fams = load("families.json", {"families": []})["families"]
    equity = float(account["equity"]) if account else rules["starting_capital"]
    cash = float(account["cash"]) if account else rules["starting_capital"]
    start = rules["starting_capital"]
    closed = [t for t in ledger if t["status"] == "closed"]
    src = trust.table()
    snaps = load("equity.json", [])
    costs = load("costs.json", {})
    emails = load("emails.json", {"log": []})["log"]
    decisions = load("decisions.json", [])
    pos_list = []
    for sym, p in (positions or {}).items():
        pos_list.append({"symbol": sym, "qty": float(p["qty"]), "avg_entry": float(p["avg_entry_price"]),
                         "price": float(p["current_price"]), "market_value": float(p["market_value"]),
                         "unrealized_pl": float(p["unrealized_pl"]),
                         "unrealized_pct": float(p["unrealized_plpc"]) * 100,
                         "weight_pct": float(p["market_value"]) / equity * 100 if equity else 0})
    spy_series = [{"t": s["t"], "spy": s["spy"]} for s in snaps if s.get("spy")]
    dash = {
        "generated_at": iso(now_utc()),
        "pilot": {k: rules[k] for k in ("pilot_start", "pilot_end", "starting_capital", "min_completed_trades")},
        "account": {"equity": equity, "cash": cash, "start": start,
                    "return_pct": (equity / start - 1) * 100, "pnl": equity - start,
                    "positions_value": equity - cash, "cash_pct": cash / equity * 100 if equity else 100,
                    "status": (account or {}).get("status", "not connected")},
        "stats": {
            "completed": len(closed), "open": len([t for t in ledger if t["status"] in ("open", "closing", "submitted")]),
            "wins": len([t for t in closed if (t.get("pnl") or 0) > 0]),
            "realized_pnl": round(sum(t.get("pnl") or 0 for t in closed), 2),
            "avg_return_pct": round(sum(t.get("return_pct") or 0 for t in closed) / len(closed), 3) if closed else None,
            "avg_alpha_pct": round(sum(t.get("alpha_pct") or 0 for t in closed) / len(closed), 3) if closed else None,
            "best": max(closed, key=lambda t: t.get("pnl") or 0, default=None),
            "worst": min(closed, key=lambda t: t.get("pnl") or 0, default=None),
        },
        "equity_history": portfolio_history() if alpaca.configured() else [],
        "snapshots": snaps[-400:],
        "spy_series": spy_series[-400:],
        "positions": pos_list,
        "trades": [{k: v for k, v in t.items() if k not in ("rules_snapshot",)} for t in ledger],
        "sources": [{"id": k, "name": v["name"], "kind": v["kind"], "prior": v["prior"],
                     "trust": v["a"] / (v["a"] + v["b"]), "trades": v["trades"], "wins": v["wins"],
                     "losses": v["losses"], "history": v["history"][-30:]} for k, v in src.items()],
        "rules": {k: rules.get(k) for k in config.DEFAULT_RULES},
        "report_recipients": [mask_email(x) for x in config.REPORT_TO + (rules.get("report_to_extra") or [])],
        "immutable": config.IMMUTABLE,
        "change_log": rules.get("change_log", []),
        "emails": [{k: e.get(k) for k in ("received_at", "from", "subject", "category", "summary", "action",
                                          "applied", "refused", "trusted")} for e in emails[-40:]],
        "costs": [{"date": d, **v} for d, v in sorted(costs.items())],
        "decisions": decisions[-30:],
        "families": fams,
        "families_note": load("families.json", {}).get("note"),
    }
    save("dashboard.json", dash, folder=os.path.join(DOCS, "data"))
    return dash
