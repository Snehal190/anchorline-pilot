"""Evening report to Karthik, sent before the US open (about 6 pm IST)."""
import html as H
from datetime import timedelta

from . import config, mail, quotes
from .util import load, money, pct, now_et, parse_iso, ET


def _since(ts, cutoff):
    d = parse_iso(ts)
    return d is not None and d >= cutoff


def build(ledger, account, plan, plan_notes, emails_since, last_report_at, rules, families_url):
    now = now_et()
    cutoff = parse_iso(last_report_at) if last_report_at else now - timedelta(hours=24)
    equity = float(account["equity"]) if account else None
    cash = float(account["cash"]) if account else None
    start = rules["starting_capital"]
    bought = [t for t in ledger if t.get("opened_at") and _since(t["opened_at"], cutoff)]
    sold = [t for t in ledger if t["status"] == "closed" and _since(t.get("closed_at"), cutoff)]
    open_t = [t for t in ledger if t["status"] in ("open", "closing")]
    closed = [t for t in ledger if t["status"] == "closed"]
    wins = [t for t in closed if (t.get("pnl") or 0) > 0]
    costs = load("costs.json", {})
    yday_cost = sum(v.get("gemini_usd", 0) for k, v in costs.items()
                    if k >= cutoff.astimezone(ET).strftime("%Y-%m-%d"))
    total_cost = sum(v.get("gemini_usd", 0) for v in costs.values())

    quiet = not bought and not sold and not plan
    headline_bits = []
    if bought:
        headline_bits.append(f"{len(bought)} bought")
    if sold:
        headline_bits.append(f"{len(sold)} sold")
    if plan:
        headline_bits.append(f"{len(plan)} planned")
    perf = f"{(equity / start - 1) * 100:+.2f}%" if equity else ""
    subject = (f"Anchorline pilot · {now.strftime('%a %d %b')} · "
               f"{', '.join(headline_bits) if headline_bits else 'no trades'} · portfolio {perf}")

    t = []  # plain text
    h = []  # html
    def sec(title):
        t.append(f"\n== {title} ==")
        h.append(f"<h3 style='font:600 12px/1.4 ui-monospace,Menlo,monospace;letter-spacing:.18em;"
                 f"text-transform:uppercase;color:#94A3B8;margin:26px 0 8px'>{H.escape(title)}</h3>")
    def para(s):
        t.append(s)
        h.append(f"<p style='margin:4px 0;color:#E2E8F0'>{H.escape(s)}</p>")

    sec("Portfolio")
    if equity is not None:
        para(f"Value {money(equity)} ({perf} since the $100,000 start). Cash {money(cash)} "
             f"({cash / equity * 100:.0f}%). Open positions: {len(open_t)}.")
    para(f"Completed trades: {len(closed)} of the {rules['min_completed_trades']} the committee needs"
         + (f"; {len(wins)} profitable." if closed else "."))

    sec("Since the last report: sold")
    if not sold:
        para("Nothing was sold.")
    for x in sold:
        para(f"{x['symbol']}: {x['qty']:.0f} shares, bought {money(x['entry_price'])}, sold {money(x['exit_price'])}: "
             f"{money(x['pnl'])} ({pct(x['return_pct'])}; S&P 500 {pct(x.get('spy_return_pct'))}). "
             f"Why it was sold: {x.get('exit_reason')}. Held {x.get('days_held', '?')} trading day(s).")
        for n in x.get("learning_notes") or []:
            para(f"   Learning: {n}")

    sec("Since the last report: bought")
    if not bought:
        para("Nothing was bought.")
    for x in bought:
        ev = (x.get("events") or [{}])[0]
        para(f"{x['symbol']}: {x['qty']:.0f} shares at {money(x.get('entry_price'))} "
             f"({money(x.get('entry_notional'))}). Why: {x['reason']}")
        para(f"   News: \"{ev.get('headline', '')}\" — {ev.get('source_name', '')}, {ev.get('published_at', '')} "
             f"{ev.get('url') or ''}")
        para(f"   Score {x['score']:.2f} (materiality {x['materiality']:.2f} × confidence {x['confidence']:.2f} × "
             f"source trust {x['trust_at_entry']:.2f}). Stop {money(x['stop_price'])}, target "
             f"{money(x['take_profit_price'])}, must sell by {x['exit_due']}.")

    sec("Positions still open")
    if not open_t:
        para("None.")
    for x in open_t:
        para(f"{x['symbol']}: {x['qty']:.0f} shares, entry {money(x.get('entry_price'))}, now "
             f"{money(x.get('current_price'))} ({pct(x.get('unrealized_pct'))}). Sell by {x.get('exit_due')}.")

    sec("Plan for tonight's session")
    if plan:
        for c in plan:
            ev = c["events"][0]
            para(f"Buy {c['symbol']} at the open (score {c['score']:.2f}): {c['reason']} "
                 f"[{ev['source_name']}: \"{ev['headline']}\"]")
    else:
        para("No new buys planned from overnight news.")
    if quiet or not plan:
        why = plan_notes.get("quiet_reason") or "No news item cleared the bar."
        para(f"Why: {why}")

    if emails_since:
        sec("Emails received")
        for e in emails_since:
            para(f"From {e['from']}: \"{e['subject']}\" — {e['category']}. {e['summary']} Action: {e['action']}.")
            for a in e.get("applied") or []:
                para(f"   applied: {a}")

    if rules.get("extra_instructions"):
        sec("Conditions in force from your emails")
        for c in rules["extra_instructions"]:
            para(c)

    sec("Cost of running the system")
    para(f"AI (Gemini) since last report: ${yday_cost:.4f}; pilot to date: ${total_cost:.4f}. "
         f"Broker, data, hosting and email: $0 (free tiers).")

    if config.DASHBOARD_URL:
        sec("Dashboard")
        para(config.DASHBOARD_URL)

    q = quotes.today()
    text = (f"Anchorline Capital — news-driven pilot\n{now.strftime('%A %d %B %Y')}\n"
            f"\n\"{q['text']}\" — {q['by']}\n" + "\n".join(t))
    text += "\n\nPaper trading only. No real money is involved."
    html = ("<div style='background:#080808;padding:28px;font:400 14px/1.6 Inter,Helvetica,Arial,sans-serif;"
            "color:#E2E8F0;max-width:720px'>"
            "<div style='font:500 11px ui-monospace,Menlo,monospace;letter-spacing:.3em;color:#94A3B8'>"
            "ANCHORLINE CAPITAL · NEWS-DRIVEN PILOT</div>"
            f"<h1 style='font:italic 400 30px/1.1 Georgia,\"DM Serif Display\",serif;color:#fff;margin:10px 0 4px'>"
            f"{H.escape(now.strftime('%A %d %B'))}</h1>"
            f"<p style='margin:8px 0 0;font:italic 15px/1.5 Georgia,serif;color:#A78BFA'>&ldquo;{H.escape(q['text'])}&rdquo;"
            f"<span style='font:11px ui-monospace,Menlo,monospace;color:#64748B'> — {H.escape(q['by'])}</span></p>"
            + "".join(h) +
            "<p style='margin-top:28px;font:11px ui-monospace,Menlo,monospace;color:#64748B'>"
            "Paper trading only. No real money is involved.</p></div>")
    return subject, html, text


def send(subject, html, text, rules):
    to = list(dict.fromkeys(config.REPORT_TO + (rules.get("report_to_extra") or [])))
    return mail.send(to, subject, html, text)
