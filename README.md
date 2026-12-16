# Anchorline Capital — News-Driven Pilot

An autonomous paper-trading system for the 14–18 Dec 2026 pilot. It reads news and filings, trades
US stocks on an **Alpaca paper account** only when a specific event justifies it, follows the
committee's rules in code, learns which sources to trust, reads Karthik's emails, sends an evening
report, and publishes a dashboard with three views.

## How it works

| Piece | What it does | File |
|---|---|---|
| Scheduler | GitHub Actions runs the engine ~16 times per trading day, so no one needs to be awake | `.github/workflows/pilot.yml` |
| News | Alpaca/Benzinga newswire, SEC EDGAR 8-K filings (with the press-release exhibit text), PR Newswire, plus Fed, BLS and MarketWatch as macro context and Google News for corroboration | `engine/news.py` |
| Judgement | Gemini reads the news and rates materiality and confidence. It never places orders or sizes trades | `engine/strategy.py`, `engine/llm.py` |
| Rules | Code enforces: ≤10% per stock (new buys sized at 8%), ≥10% cash kept free, no margin, long only, sold within 3 trading days (entry day counts), stop-loss −4% and take-profit +7% as broker-side bracket orders, everything sold by the pilot's last close | `engine/trader.py`, `engine/config.py` |
| Learning | Each source has a Beta belief about whether its trades beat the S&P 500. After each closed trade it moves up or down, weighted by the size of the miss | `engine/trust.py` |
| Email in | Reads the system Gmail inbox. Only an email from `TRUSTED_SENDERS` that passes Gmail's DMARC/DKIM check can change conditions. Changes are bounded, logged and confirmed by reply. Other emails are logged and reported, not acted on | `engine/inbox.py`, `engine/mail.py` |
| Email out | Evening report about 18:07 IST, with a backup run at 18:34 and a safety net after the open | `engine/report.py` |
| Dashboard | `docs/` on GitHub Pages: landing page, Investment head (full), Family (one family's share), Owner (summary) | `docs/` |

Score = materiality × confidence × source trust. A buy needs score ≥ 0.30, a cited event, a liquid
stock (≥ $5, ≥ $20M/day traded), and a move of under 12% since the prior close. A quiet day is allowed,
and the report says why nothing was bought.

## Setup steps (in order)

### 1. Alpaca paper account (about 5 minutes)
1. Go to https://alpaca.markets and click **Sign up**. Verify your email.
2. You land in the dashboard. Top left, make sure it says **Paper** (not Live). You get $100,000 of paper money.
3. On the Paper overview page, find **API Keys** on the right and click **Generate New Keys**.
4. Copy the **Key ID** and **Secret Key**. The secret is shown once only.
5. Put them in `.env` as `ALPACA_API_KEY_ID` and `ALPACA_API_SECRET_KEY`, or paste them to Claude.

### 2. The system's Gmail (about 10 minutes)
1. Create a new Gmail account for the system, e.g. `anchorline.pilot.<something>@gmail.com`.
2. Turn on 2-Step Verification: https://myaccount.google.com/security
3. Create an App Password: https://myaccount.google.com/apppasswords. Name it "pilot" and copy the 16-character password.
4. Set `SYSTEM_EMAIL` and `GMAIL_APP_PASSWORD` in `.env`.
5. This is the address you give the graders as the one "your system sends from and reads".

> Resend can't be the main channel. Without a verified domain it only delivers to the Resend
> account's owner. It stays configured as a fallback.

### 3. GitHub (Claude can do this with your permission)
Creates a **public** repo (free Pages hosting and unlimited Actions minutes), adds the secrets,
enables Pages from `main` / `docs`, and runs the workflow once.

Secrets: `ALPACA_API_KEY_ID`, `ALPACA_API_SECRET_KEY`, `GEMINI_API_KEYS` (comma-separated),
`RESEND_API_KEY`, `SYSTEM_EMAIL`, `GMAIL_APP_PASSWORD`, `REPORT_TO`, `TRUSTED_SENDERS`.
Variable: `DASHBOARD_URL`.

### 4. Changing who gets the reports and who is trusted
Edit the `REPORT_TO` and `TRUSTED_SENDERS` secrets (comma-separated). No code change is needed.

## Run locally
```bash
python3 -m engine.run                # phase from New York time
DRY_RUN=1 python3 -m engine.run premarket   # decide and log; no orders, no email
```

## What is public
The repo and dashboard are public. They hold paper trades, news links and fictional family names.
Email addresses are masked (`sn****@gmail.com`). All keys live in GitHub secrets and `.env`, which is git-ignored.
