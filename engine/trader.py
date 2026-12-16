"""Trade ledger, order placement, reconciliation with Alpaca, risk checks and exits."""
import math
import time
from datetime import date, timedelta

from . import alpaca, config, trust
from .util import log, load, save, now_utc, now_et, iso, parse_iso, HttpError


# ---- ledger -------------------------------------------------------------------------------------
def trades():
    return load("trades.json", [])


def save_trades(t):
    save("trades.json", t)


def open_trades(t):
    return [x for x in t if x["status"] in ("submitted", "open", "closing")]


def closed_trades(t):
    return [x for x in t if x["status"] == "closed"]


# ---- trading calendar ---------------------------------------------------------------------------
_CAL = None


def trading_days():
    global _CAL
    if _CAL is None:
        start = (date.fromisoformat(config.rules()["pilot_start"]) - timedelta(days=10)).isoformat()
        end = (date.fromisoformat(config.rules()["pilot_end"]) + timedelta(days=20)).isoformat()
        _CAL = [d["date"] for d in alpaca.calendar(start, end)]
    return _CAL


def is_trading_day(d):
    return d in trading_days()


def days_held(entry_date, today):
    """Trading days from entry to today, counting both (entry day = 1)."""
    cal = trading_days()
    return len([d for d in cal if entry_date <= d <= today])


def exit_due_date(entry_date, rules):
    cal = trading_days()
    after = [d for d in cal if d >= entry_date]
    idx = int(rules["max_hold_days"]) - 1
    due = after[min(idx, len(after) - 1)] if after else entry_date
    if rules.get("flatten_on_last_day") and due > rules["pilot_end"]:
        due = max(rules["pilot_end"], entry_date)
    return due


# ---- prices for alpha ---------------------------------------------------------------------------
def spy_price():
    try:
        return alpaca.last_price(alpaca.snapshots(["SPY"]).get("SPY"))
    except Exception as e:
        log("SPY price failed", e)
        return None


# ---- buying -------------------------------------------------------------------------------------
def size_and_buy(cands, rules, ledger, day_count, max_new):
    """Buys the best candidates while every portfolio rule holds. Returns trades placed."""
    acct = alpaca.account()
    equity = float(acct["equity"])
    cash = float(acct["cash"])
    held = alpaca.positions()
    reserve = equity * rules["min_cash_pct"] / 100
    open_count = len(held)
    placed = []
    spy = spy_price()
    for c in cands:
        if len(placed) + day_count >= max_new:
            c["skip"] = "daily new-trade limit reached"
            continue
        if open_count >= rules["max_open_positions"]:
            c["skip"] = "maximum open positions reached"
            continue
        a = alpaca.asset(c["symbol"])
        if not a or not a.get("tradable") or a.get("status") != "active":
            c["skip"] = "not tradable on Alpaca"
            continue
        snap = alpaca.snapshots([c["symbol"]]).get(c["symbol"])
        price, prev_close, _ = alpaca.bar_info(snap)
        price = price or c["price"]
        if prev_close and (price / prev_close - 1) * 100 > rules["max_chase_pct"]:
            c["skip"] = f"moved {(price/prev_close-1)*100:.1f}% before we could buy (chasing limit)"
            continue
        target = equity * min(rules["target_position_pct"], rules["max_position_pct"]) / 100
        spendable = cash - reserve
        notional = min(target, spendable)
        # Buffer 2% for slippage so the fill can't breach the cap or the cash floor.
        qty = math.floor(notional / (price * 1.02))
        if qty < 1:
            c["skip"] = f"not enough free cash (cash {cash:,.0f}, reserve {reserve:,.0f})"
            continue
        if qty * price > equity * rules["max_position_pct"] / 100:
            qty = math.floor(equity * rules["max_position_pct"] / 100 / (price * 1.02))
        stop = round(price * (1 - rules["stop_loss_pct"] / 100), 2)
        tp = round(price * (1 + rules["take_profit_pct"] / 100), 2)
        today = now_et().strftime("%Y-%m-%d")
        tid = f"T{now_et().strftime('%m%d')}-{c['symbol']}-{int(time.time()) % 100000}"
        trade = {
            "id": tid, "symbol": c["symbol"], "side": "long", "status": "submitted",
            "created_at": iso(now_utc()), "entry_date": today, "qty": qty,
            "est_price": price, "stop_price": stop, "take_profit_price": tp,
            "exit_due": exit_due_date(today, rules), "score": c["score"],
            "materiality": c["materiality"], "confidence": c["confidence"], "trust_at_entry": c["trust"],
            "sector": c.get("sector"), "event_type": c.get("event_type"),
            "reason": c["reason"], "risks": c.get("risks"), "sources": c["sources"],
            "events": [{k: e.get(k) for k in ("id", "source", "source_name", "headline", "url", "published_at")}
                       for e in c["events"]],
            "spy_entry": spy, "rules_snapshot": {k: rules[k] for k in
                                                ("max_position_pct", "max_hold_days", "stop_loss_pct",
                                                 "take_profit_pct", "min_score")},
        }
        if config.DRY_RUN:
            trade["status"] = "dry_run"
            log("DRY RUN buy", c["symbol"], qty, price)
        else:
            try:
                o = alpaca.buy(c["symbol"], qty, tid, stop_price=stop, take_profit=tp)
                trade["entry_order_id"] = o["id"]
                trade["bracket"] = o.get("order_class") == "bracket"
                log("BUY placed", c["symbol"], qty, "~", price)
            except HttpError as e:
                c["skip"] = f"order rejected: {e.body[:160]}"
                log("buy rejected", c["symbol"], e)
                continue
        ledger.append(trade)
        placed.append(trade)
        cash -= qty * price
        open_count += 1
    save_trades(ledger)
    return placed


# ---- reconciliation -----------------------------------------------------------------------------
def _fill_from_orders(symbol, after_iso):
    """Average price and time of sell fills for a symbol after a time."""
    qty, value, last_t, kinds = 0.0, 0.0, None, []
    for o in alpaca.orders(status="closed", symbols=symbol, after=after_iso):
        cands = [o] + (o.get("legs") or [])
        for x in cands:
            if x.get("side") == "sell" and float(x.get("filled_qty") or 0) > 0:
                q = float(x["filled_qty"])
                qty += q
                value += q * float(x["filled_avg_price"])
                last_t = max(last_t or x["filled_at"], x["filled_at"])
                kinds.append(x.get("type"))
    if qty == 0:
        return None
    return {"qty": qty, "price": value / qty, "at": last_t, "types": kinds}


def reconcile(ledger):
    """Bring the ledger in line with the broker. Returns trades that closed in this pass."""
    if config.DRY_RUN:
        return []
    closed_now = []
    held = alpaca.positions()
    for t in ledger:
        if t["status"] == "submitted":
            o = alpaca.order(t["entry_order_id"])
            filled = float(o.get("filled_qty") or 0)
            if filled > 0:
                t.update(status="open", qty=filled, entry_price=float(o["filled_avg_price"]),
                         opened_at=o.get("filled_at"))
                t["entry_notional"] = round(filled * t["entry_price"], 2)
            elif o["status"] in ("canceled", "expired", "rejected", "done_for_day"):
                t.update(status="cancelled", cancel_reason=f"entry order {o['status']}")
        if t["status"] in ("open", "closing"):
            pos = held.get(t["symbol"])
            if pos and float(pos["qty"]) > 0:
                t["current_price"] = float(pos["current_price"])
                t["unrealized_pl"] = float(pos["unrealized_pl"])
                t["unrealized_pct"] = float(pos["unrealized_plpc"]) * 100
                continue
            fill = _fill_from_orders(t["symbol"], t.get("opened_at") or t["created_at"])
            if not fill:
                continue
            exit_reason = t.get("exit_reason")
            if not exit_reason:
                if ("stop" in fill["types"] or "stop_limit" in fill["types"]) and t.get("stop_raised"):
                    exit_reason = "break-even stop hit (profit protected)"
                elif "stop" in fill["types"] or "stop_limit" in fill["types"]:
                    exit_reason = f"stop-loss hit (-{t['rules_snapshot']['stop_loss_pct']}%)"
                elif "limit" in fill["types"]:
                    exit_reason = f"take-profit hit (+{t['rules_snapshot']['take_profit_pct']}%)"
                else:
                    exit_reason = "closed"
            spy_exit = spy_price()
            ret = (fill["price"] / t["entry_price"] - 1) * 100
            spy_ret = ((spy_exit / t["spy_entry"] - 1) * 100) if spy_exit and t.get("spy_entry") else 0.0
            t.update(status="closed", exit_price=round(fill["price"], 4), closed_at=fill["at"],
                     exit_reason=exit_reason, pnl=round((fill["price"] - t["entry_price"]) * t["qty"], 2),
                     return_pct=round(ret, 3), spy_exit=spy_exit, spy_return_pct=round(spy_ret, 3),
                     alpha_pct=round(ret - spy_ret, 3),
                     days_held=days_held(t["entry_date"], (parse_iso(fill["at"]) or now_utc())
                                         .astimezone(now_et().tzinfo).strftime("%Y-%m-%d")))
            trust.learn(t)
            closed_now.append(t)
            log("CLOSED", t["symbol"], f"{ret:+.2f}%", exit_reason)
    save_trades(ledger)
    return closed_now


# ---- exits and risk -----------------------------------------------------------------------------
def exit_trade(t, reason):
    if config.DRY_RUN:
        log("DRY RUN exit", t["symbol"], reason)
        return
    try:
        o = alpaca.close_position(t["symbol"])
        t.update(status="closing", exit_reason=reason, exit_order_id=(o or {}).get("id"))
        log("EXIT", t["symbol"], reason)
    except HttpError as e:
        if e.status == 404:  # position already gone (bracket leg filled)
            return
        log("exit failed", t["symbol"], e)


def risk_checks(ledger, rules, phase, exit_signals=()):
    """Enforce position cap, hold limit, stops (when no bracket), early exits on bad news,
    cash floor. Returns a list of actions taken."""
    actions = []
    acct = alpaca.account()
    equity = float(acct["equity"])
    held = alpaca.positions()
    today = now_et().strftime("%Y-%m-%d")
    by_sym = {t["symbol"]: t for t in ledger if t["status"] in ("open", "closing")}
    bad_news = {e["symbol"]: e for e in exit_signals}

    for sym, pos in held.items():
        t = by_sym.get(sym)
        mv = float(pos["market_value"])
        pl_pct = float(pos["unrealized_plpc"]) * 100
        if t is None:
            actions.append(f"{sym}: position not opened by the system; left untouched and flagged")
            continue
        if t["status"] == "closing":
            continue
        due = exit_due_date(t["entry_date"], rules)  # recomputed so emailed rule changes apply
        t["exit_due"] = due
        late_in_day = phase in ("close", "after")
        if today > due or (today == due and late_in_day):
            exit_trade(t, f"holding limit: {rules['max_hold_days']} trading day(s)"
                          + (" / pilot ends" if due == rules["pilot_end"] else ""))
            actions.append(f"{sym}: sold at holding limit")
            continue
        if sym in bad_news:
            exit_trade(t, "early exit on negative news: " + bad_news[sym]["reason"][:200])
            actions.append(f"{sym}: sold early on negative news")
            continue
        # Lock in a winner: once up enough, raise the broker-side stop to just above the entry price.
        if t.get("bracket") and not t.get("stop_raised") and pl_pct >= rules.get("breakeven_trigger_pct", 2.0) \
                and not config.DRY_RUN:
            new_stop = round(float(t["entry_price"]) * 1.002, 2)
            for o in alpaca.open_orders(sym):
                legs = [o] + (o.get("legs") or [])
                for leg in legs:
                    if leg.get("side") == "sell" and leg.get("type") == "stop" and leg.get("status") in ("new", "held", "accepted"):
                        try:
                            alpaca.patch(f"/v2/orders/{leg['id']}", {"stop_price": f"{new_stop:.2f}"})
                            t["stop_raised"] = True
                            t["stop_price"] = new_stop
                            t.setdefault("notes", []).append(f"{today}: up {pl_pct:.1f}%, stop raised to {new_stop} (break-even)")
                            actions.append(f"{sym}: up {pl_pct:.1f}%, stop moved to break-even {new_stop}")
                        except HttpError as e:
                            log("stop raise failed", sym, e)
        if not t.get("bracket"):
            if t.get("entry_price") and pl_pct >= rules.get("breakeven_trigger_pct", 2.0):
                t["stop_raised"] = True
            floor = 0.2 if t.get("stop_raised") else -rules["stop_loss_pct"]
            if t.get("stop_raised") and pl_pct <= floor:
                exit_trade(t, f"break-even stop ({pl_pct:+.1f}%)")
                actions.append(f"{sym}: break-even stop")
                continue
            if pl_pct <= -rules["stop_loss_pct"]:
                exit_trade(t, f"stop-loss ({pl_pct:.1f}%)")
                actions.append(f"{sym}: stop-loss")
                continue
            if pl_pct >= rules["take_profit_pct"]:
                exit_trade(t, f"take-profit ({pl_pct:+.1f}%)")
                actions.append(f"{sym}: take-profit")
                continue
        weight = mv / equity * 100
        if weight > rules["max_position_pct"] and not config.DRY_RUN:
            excess = mv - equity * (rules["max_position_pct"] - 0.5) / 100
            qty = math.ceil(excess / float(pos["current_price"]))
            if 0 < qty < float(pos["qty"]):
                try:
                    alpaca.sell_qty(sym, qty, f"{t['id']}-trim-{int(time.time()) % 100000}")
                    t["qty"] = float(pos["qty"]) - qty
                    t.setdefault("notes", []).append(f"{today}: trimmed {qty} shares, weight was {weight:.1f}%")
                    t["bracket"] = False  # legs were cancelled; stops now enforced by the code
                    actions.append(f"{sym}: trimmed {qty} shares (weight {weight:.1f}% > cap)")
                except HttpError as e:
                    log("trim failed", sym, e)
    if float(acct["cash"]) < 0:
        actions.append(f"WARNING: cash below zero ({float(acct['cash']):,.2f}); selling the weakest position")
        worst = sorted(held.values(), key=lambda p: float(p["unrealized_plpc"]))
        if worst and worst[0]["symbol"] in by_sym:
            exit_trade(by_sym[worst[0]["symbol"]], "restore cash above zero")
    save_trades(ledger)
    return actions
