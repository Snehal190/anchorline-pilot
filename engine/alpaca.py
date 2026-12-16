"""Thin Alpaca REST client (paper trading + market data + news)."""
from . import config
from .util import http, log, HttpError


def _h():
    return {"APCA-API-KEY-ID": config.ALPACA_KEY, "APCA-API-SECRET-KEY": config.ALPACA_SECRET}


def configured():
    return bool(config.ALPACA_KEY and config.ALPACA_SECRET)


def get(path, **params):
    return http("GET", config.ALPACA_BASE + path, headers=_h(), params=params or None)


def post(path, body):
    return http("POST", config.ALPACA_BASE + path, headers=_h(), body=body, retries=0)


def patch(path, body):
    return http("PATCH", config.ALPACA_BASE + path, headers=_h(), body=body, retries=0)


def delete(path, **params):
    return http("DELETE", config.ALPACA_BASE + path, headers=_h(), params=params or None, retries=0)


def data(path, **params):
    return http("GET", config.ALPACA_DATA + path, headers=_h(), params=params or None)


# ---- trading ----------------------------------------------------------------------------------
def account():
    return get("/v2/account")


def clock():
    return get("/v2/clock")


def calendar(start, end):
    return get("/v2/calendar", start=start, end=end)


def positions():
    return {p["symbol"]: p for p in get("/v2/positions")}


def asset(symbol):
    try:
        return get(f"/v2/assets/{symbol}")
    except HttpError as e:
        if e.status == 404:
            return None
        raise


def order(order_id):
    return get(f"/v2/orders/{order_id}", nested="true")


def orders(status="all", symbols=None, after=None, limit=200):
    return get("/v2/orders", status=status, symbols=symbols, after=after, limit=limit,
               direction="desc", nested="true")


def open_orders(symbol=None):
    return orders(status="open", symbols=symbol)


def cancel_orders_for(symbol):
    for o in open_orders(symbol):
        try:
            delete(f"/v2/orders/{o['id']}")
        except HttpError as e:
            log("cancel failed", symbol, e)


def buy(symbol, qty, client_id, stop_price=None, take_profit=None):
    """Market buy of whole shares. With stop/take-profit it is a bracket order, so the
    broker protects the position between our runs."""
    body = {"symbol": symbol, "qty": str(int(qty)), "side": "buy", "type": "market",
            "time_in_force": "day", "client_order_id": client_id}
    if stop_price and take_profit:
        body.update({"order_class": "bracket", "time_in_force": "gtc",
                     "take_profit": {"limit_price": f"{take_profit:.2f}"},
                     "stop_loss": {"stop_price": f"{stop_price:.2f}"}})
    try:
        return post("/v2/orders", body)
    except HttpError as e:
        if "order_class" in body:
            log("bracket rejected, falling back to plain market order:", e)
            body = {k: v for k, v in body.items() if k not in ("order_class", "take_profit", "stop_loss")}
            body["time_in_force"] = "day"
            return post("/v2/orders", body)
        raise


def close_position(symbol):
    cancel_orders_for(symbol)
    return delete(f"/v2/positions/{symbol}")


def sell_qty(symbol, qty, client_id):
    cancel_orders_for(symbol)
    return post("/v2/orders", {"symbol": symbol, "qty": str(int(qty)), "side": "sell",
                               "type": "market", "time_in_force": "day", "client_order_id": client_id})


# ---- market data ------------------------------------------------------------------------------
def snapshots(symbols):
    out = {}
    symbols = sorted(set(symbols))
    for i in range(0, len(symbols), 50):
        chunk = symbols[i:i + 50]
        try:
            res = data("/v2/stocks/snapshots", symbols=",".join(chunk), feed=config.ALPACA_FEED)
            out.update(res or {})
        except HttpError as e:
            log("snapshot error", e)
    return out


def last_price(snap):
    if not snap:
        return None
    for key, field in (("latestTrade", "p"), ("minuteBar", "c"), ("dailyBar", "c"), ("prevDailyBar", "c")):
        v = (snap.get(key) or {}).get(field)
        if v:
            return float(v)
    return None


# The free IEX feed reports roughly 2-5% of consolidated US volume; scale it to estimate the whole market.
IEX_VOLUME_SHARE = 0.03


def bar_info(snap):
    """(price, prior_close, est_dollar_volume) from a snapshot. Before today's open the latest
    daily bar is yesterday's, so the prior close is that bar's close, not prevDailyBar's."""
    if not snap:
        return None, None, 0.0
    from .util import now_et
    price = last_price(snap)
    daily = snap.get("dailyBar") or {}
    prev = snap.get("prevDailyBar") or {}
    today = now_et().strftime("%Y-%m-%d")
    daily_day = (daily.get("t") or "")[:10]
    if daily and daily_day and daily_day < today:
        prior, vol_bar = daily.get("c"), daily
    else:
        prior, vol_bar = prev.get("c"), prev
    dv = (vol_bar.get("v") or 0) * (vol_bar.get("vw") or vol_bar.get("c") or 0)
    if config.ALPACA_FEED == "iex":
        dv = dv / IEX_VOLUME_SHARE
    return price, prior, dv


def news(start_iso, end_iso=None, symbols=None, limit=50, max_pages=8):
    items, token = [], None
    for _ in range(max_pages):
        res = data("/v1beta1/news", start=start_iso, end=end_iso, symbols=symbols, limit=limit,
                   sort="desc", include_content="false", page_token=token)
        items.extend(res.get("news", []))
        token = res.get("next_page_token")
        if not token:
            break
    return items
