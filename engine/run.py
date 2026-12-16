"""Entry point. Run every 30-60 minutes by the scheduler:  python -m engine.run [phase]
The phase is worked out from New York time unless given."""
import sys
import time
import traceback
from datetime import timedelta

from . import alpaca, config, inbox, news, publish, report, strategy, trader
from .util import load, save, log, now_et, now_utc, iso, parse_iso, run_log


def phase_now():
    t = now_et()
    hm = t.hour * 60 + t.minute
    if hm < 9 * 60 + 25:
        return "premarket"
    if hm < 10 * 60 + 45:
        return "open"
    if hm < 15 * 60:
        return "intraday"
    if hm < 16 * 60:
        return "close"
    return "after"


def lessons(ledger):
    out = []
    for t in [x for x in ledger if x["status"] == "closed"][-10:]:
        out.append(f"{t['symbol']} ({', '.join(t.get('sources') or [])}; {t.get('event_type') or 'event'}): "
                   f"{t.get('return_pct', 0):+.2f}% vs S&P 500 {t.get('spy_return_pct', 0):+.2f}% — {t.get('exit_reason')}")
    return out


def scan_and_decide(state, rules, ledger, held):
    since = parse_iso(state.get("last_news_scan")) or (now_utc() - timedelta(hours=rules["max_news_age_hours"]))
    since = max(since - timedelta(minutes=5), now_utc() - timedelta(hours=rules["max_news_age_hours"]))
    items, errors = news.collect(since)
    state["last_news_scan"] = iso(now_utc())
    macro = [i for i in items if i["kind"] == "macro"]
    evals, notes = strategy.evaluate(items, rules, set(held), macro, lessons(ledger))
    today = now_et().strftime("%Y-%m-%d")
    traded_today = {t["symbol"] for t in ledger if t.get("entry_date") == today}
    traded_today |= {t["symbol"] for t in ledger if t["status"] == "closed"
                     and (t.get("closed_at") or "")[:10] == now_utc().strftime("%Y-%m-%d")}
    buys, rejects, exits = strategy.screen(evals, rules, set(held), traded_today)
    save_news_feed(items, evals, buys)
    notes["source_errors"] = errors
    if not buys:
        if not items:
            notes["quiet_reason"] = "No new company news or filings arrived since the last check."
        elif not evals:
            notes["quiet_reason"] = (f"Read {len(items)} news items and filings; none was about a liquid, "
                                     f"tradable US stock with a material event "
                                     f"({len(notes.get('dropped', []))} removed by price/liquidity filters).")
        else:
            top = evals[0]
            notes["quiet_reason"] = (f"Read {len(items)} items and assessed {len(evals)} stocks. None cleared the "
                                     f"bar (score ≥ {rules['min_score']:.2f}). Closest: {top['symbol']} at "
                                     f"{top['score']:.2f} — {top['reason'][:220]}")
    return buys, rejects, exits, evals, notes, items


def save_news_feed(items, evals, buys):
    """Latest news for the dashboard's ticker and flashcards, with the system's verdict where it has one."""
    verdict = {e["symbol"]: e for e in evals}
    bought = {b["symbol"] for b in buys}
    feed = load("news_feed.json", [])
    fresh = []
    for it in items[:150]:
        if it["kind"] != "company" or not it["symbols"]:
            continue
        sym = next((s for s in it["symbols"] if s in verdict), it["symbols"][0])
        e = verdict.get(sym)
        fresh.append({"id": it["id"], "t": it.get("published_at"), "headline": it["headline"][:220],
                      "source": it["source_name"], "url": it.get("url"), "symbol": sym,
                      "verdict": ("buy" if sym in bought else (e["action"] if e else "not shortlisted")),
                      "score": e["score"] if e else None,
                      "change_pct": round(e["change_pct"], 2) if e and e.get("change_pct") is not None else None,
                      "note": (e["reason"][:200] if e else "")})
    ids = {f["id"] for f in fresh}
    feed = fresh + [f for f in feed if f["id"] not in ids]
    feed.sort(key=lambda f: (f.get("score") is not None, f.get("t") or ""), reverse=True)
    save("news_feed.json", feed[:120])


def record_decision(phase, evals, rejects, placed, notes, items, actions):
    d = load("decisions.json", [])
    d.append({
        "t": iso(now_utc()), "phase": phase, "items_read": len(items or []),
        "stocks_assessed": len(evals or []),
        "top": [{"symbol": e["symbol"], "action": e["action"], "score": e["score"], "reason": e["reason"][:260],
                 "source": ", ".join(e["sources"])} for e in (evals or [])[:8]],
        "rejected": (rejects or [])[:10],
        "bought": [t["symbol"] for t in placed or []],
        "quiet_reason": (notes or {}).get("quiet_reason"),
        "market_note": (notes or {}).get("market_note"),
        "risk_actions": actions or [],
    })
    save("decisions.json", d[-300:])


def alert(state, kind, title, detail):
    """Emails the system's own mailbox when something breaks (at most once per 2 hours per kind)."""
    last = parse_iso((state.get("alerts") or {}).get(kind))
    if last and now_utc() - last < timedelta(hours=2):
        return
    if not config.SYSTEM_EMAIL:
        return
    try:
        from . import mail
        body = f"{title}\n\nTime: {iso(now_utc())}\n\n{detail}"
        ok, ch, _ = mail.send([config.SYSTEM_EMAIL], f"[Anchorline alert] {title}",
                              "<pre>" + body.replace("<", "&lt;") + "</pre>", body)
        state.setdefault("alerts", {})[kind] = iso(now_utc())
        state.setdefault("alert_log", []).append({"t": iso(now_utc()), "kind": kind, "title": title, "sent": ok})
        state["alert_log"] = state["alert_log"][-30:]
    except Exception as e:
        log("alert failed", e)


def main(phase=None):
    t0 = time.time()
    rules = config.rules()
    config.check_paper()
    phase = phase or phase_now()
    today = now_et().strftime("%Y-%m-%d")
    state = load("state.json", {"runs": []})
    log(f"run phase={phase} et={now_et():%Y-%m-%d %H:%M} dry_run={config.DRY_RUN}")

    emails = inbox.process()
    rules = config.rules()  # may have changed by email
    ledger = trader.trades()

    account, positions = None, {}
    have_broker = alpaca.configured()
    if not have_broker:
        log("Alpaca keys missing: trading steps skipped")
    trading_day = have_broker and trader.is_trading_day(today)
    in_window = rules["pilot_start"] <= today <= rules["pilot_end"]
    can_buy = trading_day and in_window and not rules.get("trading_paused")
    # Capital protection: if the portfolio is down more than the guard, buy half size and demand stronger news.
    if have_broker:
        try:
            eq = float(alpaca.account()["equity"])
            if eq < rules["starting_capital"] * (1 - rules.get("drawdown_guard_pct", 2.0) / 100):
                rules = dict(rules, target_position_pct=rules["target_position_pct"] / 2,
                             min_score=round(rules["min_score"] + 0.10, 2))
                log("capital protection mode: half-size buys, min score", rules["min_score"])
                state["protection_mode"] = True
            else:
                state["protection_mode"] = False
        except Exception as e:
            log("drawdown check failed", e)

    placed, evals, rejects, notes, items, actions = [], [], [], {}, [], []
    try:
        if have_broker:
            trader.reconcile(ledger)
            positions = alpaca.positions()
        clock = alpaca.clock() if have_broker else {"is_open": False}

        # The evening report goes out before the open; if that run was missed, the first run after the open sends it.
        # Report time: 19:00 IST = 08:30 New York (December).
        et_min = now_et().hour * 60 + now_et().minute
        report_due = state.get("report_day") != today and (trading_day or not have_broker) and (
            (phase == "premarket" and et_min >= 8 * 60 + 30) or (phase == "open" and in_window))
        if report_due:
            plan = []
            existing = state.get("plan") or {}
            if can_buy and existing.get("date") == today:
                # Plan is made once a day; only the report is retried. Once placed, buys show as "bought", not "planned".
                plan = [] if existing.get("executed") else existing.get("items", [])
                notes["quiet_reason"] = existing.get("quiet_reason")
            elif can_buy:
                buys, rejects, exits, evals, notes, items = scan_and_decide(state, rules, ledger, positions)
                slots = max(0, rules["max_open_positions"] - len(positions))
                plan = buys[:min(slots, rules["max_new_trades_per_day"])]
                state["plan"] = {"date": today, "executed": False, "quiet_reason": notes.get("quiet_reason"),
                                 "items": [{k: v for k, v in c.items()} for c in plan]}
            elif not in_window:
                notes["quiet_reason"] = "Outside the pilot window."
            elif rules.get("trading_paused"):
                notes["quiet_reason"] = "Trading is paused by the investment head's instruction."
            elif not have_broker:
                notes["quiet_reason"] = "Broker keys are not configured yet, so no trades could be placed."
            account = alpaca.account() if have_broker else None
            emails_since = [e for e in load("emails.json", {"log": []})["log"]
                            if not state.get("last_report_at") or e["received_at"] >= state["last_report_at"]]
            subj, html, text = report.build(ledger, account, plan, notes, emails_since,
                                            state.get("last_report_at"), rules, None)
            ok, channel, detail = report.send(subj, html, text, rules)
            log("report", "sent via " + channel if ok else "FAILED: " + detail)
            if not ok:
                alert(state, "report", "Evening report could not be sent", detail)
            if ok:
                state["report_day"] = today
                state["last_report_at"] = iso(now_utc())
            state.setdefault("reports", []).append({"t": iso(now_utc()), "subject": subj, "ok": ok,
                                                    "channel": channel, "detail": detail[:200]})

        if trading_day and clock.get("is_open"):
            day_count = len([t for t in ledger if t.get("entry_date") == today and t["status"] != "cancelled"])
            hm = now_et().hour * 60 + now_et().minute
            hh, mm = (rules.get("last_day_buy_cutoff_et") or "12:00").split(":")
            last_buy_minute = int(hh) * 60 + int(mm) if today == rules["pilot_end"] else 15 * 60
            if can_buy and phase in ("open", "intraday") and hm < last_buy_minute:
                plan = state.get("plan") or {}
                if plan.get("date") == today and not plan.get("executed"):
                    placed += trader.size_and_buy(plan["items"], rules, ledger, day_count,
                                                  rules["max_new_trades_per_day"])
                    plan["executed"] = True
                    day_count += len(placed)
                buys, rejects2, exits, evals, notes, items = scan_and_decide(state, rules, ledger,
                                                                            alpaca.positions())
                rejects += rejects2
                if buys:
                    placed += trader.size_and_buy(buys, rules, ledger, day_count,
                                                  rules["max_new_trades_per_day"])
                actions += trader.risk_checks(ledger, rules, phase, exits)
            else:
                actions += trader.risk_checks(ledger, rules, phase)
            if phase in ("close",) or placed or actions:
                time.sleep(15)
                trader.reconcile(ledger)
        # After the last close of the pilot, one final report.
        if phase == "after" and today >= rules["pilot_end"] and not state.get("final_report_at") and have_broker:
            trader.reconcile(ledger)
            account = alpaca.account()
            subj, html, text = report.build(ledger, account, [], {"quiet_reason": "The pilot has ended; no new trades."},
                                            [], state.get("last_report_at"), rules, None)
            subj = subj.replace("Anchorline pilot ·", "Anchorline pilot · FINAL ·")
            ok, channel, detail = report.send(subj, html, text, rules)
            if ok:
                state["final_report_at"] = iso(now_utc())
            state.setdefault("reports", []).append({"t": iso(now_utc()), "subject": subj, "ok": ok,
                                                    "channel": channel, "detail": detail[:200]})
        if have_broker:
            account = alpaca.account()
            positions = alpaca.positions()
            snaps = load("equity.json", [])
            snaps.append({"t": iso(now_utc()), "equity": float(account["equity"]), "cash": float(account["cash"]),
                          "spy": trader.spy_price(), "phase": phase})
            save("equity.json", snaps[-2000:])
    except Exception as e:
        log("RUN ERROR", e)
        traceback.print_exc()
        state.setdefault("errors", []).append({"t": iso(now_utc()), "phase": phase, "error": str(e)[:500]})
        state["errors"] = state["errors"][-50:]
        alert(state, "error", f"Run error in phase {phase}", traceback.format_exc()[-3000:])
    finally:
        record_decision(phase, evals, rejects, placed, notes, items, actions)
        costs = load("costs.json", {})
        d = costs.setdefault(today, {"gemini_calls": 0, "input_tokens": 0, "output_tokens": 0, "thought_tokens": 0,
                                     "gemini_usd": 0.0, "by_purpose": {}, "runs": 0, "actions_minutes": 0.0})
        d["runs"] += 1
        d["actions_minutes"] = round(d["actions_minutes"] + (time.time() - t0) / 60, 2)
        save("costs.json", costs)
        state["runs"] = (state.get("runs") or [])[-200:] + [{"t": iso(now_utc()), "phase": phase,
                                                             "seconds": round(time.time() - t0, 1),
                                                             "placed": len(placed), "emails": len(emails)}]
        save("state.json", state)
        publish.build(trader.trades(), account, config.rules(), positions)
        log(f"done in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
