"""Settings. Secrets come from environment variables (GitHub Actions secrets, or a local .env).
Pilot conditions live in data/rules.json so that Karthik's emails can change them."""
import os

from .util import ROOT, load, save

# ---- load a local .env if present (never committed) -------------------------------------------
_env_path = os.path.join(ROOT, ".env")
if os.path.exists(_env_path):
    with open(_env_path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def env(name, default=""):
    v = os.environ.get(name, "")
    return v if v != "" else default


def env_list(name, default=""):
    return [x.strip() for x in env(name, default).split(",") if x.strip()]


# ---- secrets / endpoints -------------------------------------------------------------------------
ALPACA_KEY = env("ALPACA_API_KEY_ID")
ALPACA_SECRET = env("ALPACA_API_SECRET_KEY")
# Paper only. The engine refuses to start against any other host.
ALPACA_BASE = env("ALPACA_BASE_URL", "https://paper-api.alpaca.markets")
ALPACA_DATA = "https://data.alpaca.markets"
ALPACA_FEED = env("ALPACA_DATA_FEED", "iex")  # free plan: iex

GEMINI_KEYS = env_list("GEMINI_API_KEYS")
GEMINI_MODEL = env("GEMINI_MODEL", "gemini-3.5-flash")
# Estimated list prices, USD per 1M tokens. Thought tokens are billed as output.
GEMINI_PRICE_IN = float(env("GEMINI_PRICE_IN_PER_M", "0.50"))
GEMINI_PRICE_OUT = float(env("GEMINI_PRICE_OUT_PER_M", "3.00"))

# The system's own mailbox (sends reports, reads Karthik's instructions).
SYSTEM_EMAIL = env("SYSTEM_EMAIL")
GMAIL_APP_PASSWORD = env("GMAIL_APP_PASSWORD")
RESEND_API_KEY = env("RESEND_API_KEY")
RESEND_FROM = env("RESEND_FROM", "Anchorline Pilot <onboarding@resend.dev>")

# Who receives the evening report, and whose emails may change the pilot's conditions.
REPORT_TO = env_list("REPORT_TO")
TRUSTED_SENDERS = [x.lower() for x in env_list("TRUSTED_SENDERS")]

DASHBOARD_URL = env("DASHBOARD_URL", "")
# SEC asks automated clients to declare a contact email in the User-Agent; it uses the system mailbox.
SEC_USER_AGENT = env("SEC_USER_AGENT", f"AnchorlinePilot/1.0 {SYSTEM_EMAIL or 'pilot-bot@example.com'}")

DRY_RUN = env("DRY_RUN", "0") == "1"  # decide and log, but place no orders and send no email

# ---- pilot conditions (changeable by email from a trusted sender) --------------------------------
DEFAULT_RULES = {
    "pilot_start": "2026-12-14",
    "pilot_end": "2026-12-18",
    "starting_capital": 100000.0,
    "min_completed_trades": 20,
    "max_position_pct": 10.0,        # committee: no stock above 10% of the portfolio
    "target_position_pct": 5.0,      # small positions: many independent bets, none can hurt much
    "min_cash_pct": 10.0,            # never spend the last 10% of cash; never use margin
    "max_hold_days": 3,              # trading days, counting the entry day
    "max_open_positions": 12,
    "max_new_trades_per_day": 10,
    "stop_loss_pct": 3.0,
    "take_profit_pct": 4.0,
    "min_score": 0.30,               # materiality x confidence x source trust
    "min_price": 5.0,
    "min_dollar_volume": 20000000.0, # previous day's traded value
    "max_chase_pct": 8.0,            # skip if the stock already moved more than this since the news
    "max_news_age_hours": 20,
    "flatten_on_last_day": True,
    "breakeven_trigger_pct": 2.0,    # once up this much, move the stop to just above the entry price
    "drawdown_guard_pct": 2.0,       # portfolio down more than this: half-size buys, higher bar
    "last_day_buy_cutoff_et": "12:00",
    "trading_paused": False,
    "blocked_symbols": [],
    "allowed_symbols": [],           # empty = any
    "blocked_sectors": [],
    "extra_instructions": [],        # free-text conditions from Karthik, given to the model every run
}

# Bounds for values an email may set. Anything outside is clipped and reported back.
RULE_BOUNDS = {
    "max_position_pct": (0.5, 20.0),
    "target_position_pct": (0.5, 20.0),
    "min_cash_pct": (0.0, 90.0),
    "max_hold_days": (1, 10),
    "max_open_positions": (0, 30),
    "max_new_trades_per_day": (0, 30),
    "stop_loss_pct": (0.5, 50.0),
    "take_profit_pct": (0.5, 100.0),
    "min_score": (0.0, 1.0),
    "min_price": (0.0, 1000.0),
    "min_dollar_volume": (0.0, 1e11),
    "max_chase_pct": (0.0, 100.0),
    "max_news_age_hours": (1, 96),
    "breakeven_trigger_pct": (0.5, 20.0),
    "drawdown_guard_pct": (0.5, 50.0),
    "min_completed_trades": (0, 500),
}

# Rules no email can change.
IMMUTABLE = [
    "Paper account only (paper-api.alpaca.markets).",
    "Long positions only, paid from cash: no margin, no short selling, cash never below zero.",
    "Every position must come from a specific, cited news event or filing.",
    "Only emails from the trusted sender, passing Gmail's sender authentication, can change conditions.",
]


def rules():
    r = dict(DEFAULT_RULES)
    r.update(load("rules.json", {}))
    return r


def save_rules(r):
    save("rules.json", r)


def check_paper():
    if "paper-api.alpaca.markets" not in ALPACA_BASE:
        raise SystemExit("Refusing to run: ALPACA_BASE_URL is not the paper trading endpoint.")
