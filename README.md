# FinCap / FinMate AI V8 Release Candidate

**[Release guide: V4–V8 operations and deployment](RELEASE_GUIDE.md).** This is a private production-oriented candidate; verified real-market credentials, prospective performance and target-host testing are release gates.

**Start with [V3_GUIDE.md](V3_GUIDE.md)** for the agent command center, persistent scheduled research, calibrated ensemble, journal, and optional local AI companion.

**Start with [V2_GUIDE.md](V2_GUIDE.md) for current setup, free Upstox integration, research workflow, audit journal and paper trading.** The remainder documents the original V1 foundation retained in V2.

Private Indian-market research workspace. Runs on your computer with no required subscription, paid LLM, cloud database or API. This is a local-first research MVP, not a trading system or regulated advisory service. No guaranteed accuracy.

## Windows (recommended)
1. Install Python 3.11 or 3.12 from https://www.python.org/downloads/ (select Add Python to PATH).
2. Extract this ZIP.
3. Open the extracted finmate folder and double-click start_windows.bat. Keep the command window open; the initial dependency installation needs internet.
4. Open http://127.0.0.1:8000 in Chrome/Edge. Create your own account (email + password of at least 10 characters). No verification email is sent; it is a local account.
5. Stop the server with Ctrl+C. Restart by running the same batch file.

Alternatively in PowerShell:
```
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Mac/Linux: run `sh start.sh`.

## First run
- Portfolio: add your actual holdings manually or normalize an exported statement into the columns shown in examples/holdings_template.csv. The examples are fictional. CSV imports append rows, so avoid duplicate positions. Update mark price and date yourself; empty marks stay unpriced.
- Watchlist: track any instrument by unique, exchange-prefixed identifier. Use full expiry / strike for contracts.
- Market data: import daily OHLCV CSV with date,open,high,low,close,volume. Obtain data legally from your provider. Source label must explain provenance and corporate-action adjustment. There is no included live feed or licensed historical market dataset. Dates must be ascending or sortable, unique, past/current ISO YYYY-MM-DD, valid prices/volumes; keep one session per day. Import replaces an existing symbol's candles atomically. Maximum 10,000 rows.
- Demo: import examples/synthetic_daily_candles.csv under symbol DEMO and source **Synthetic demo**; the output is explicitly blocked from trading. These 680 candles are generated, not Indian-market history.
- Research lab: choose imported symbol, horizon and round-trip cost assumption. 5 sessions is the swing mode, 20/60 sessions position research. Compare direction accuracy, Brier score, equity curves, maximum drawdown and always-long same-window baseline.
- Model history: view stored runs and assumptions. It does not track realized forecast outcomes automatically yet.
- Financial friend: local, transparent rule-based summaries for portfolio, concentration/missing marks and stored research. No generative LLM, autonomous agent orchestration, financial news or fundamental feed yet.

## Groww integration
Optional read-only holdings preview uses official GET https://api.groww.in/v1/holdings/user (https://groww.in/trade-api/docs/curl/portfolio). No order endpoint is implemented. Get a supported access token in your own Groww developer account (do not share broker credentials). Current Groww free trial excludes live market data and backtesting APIs; check https://groww.in/trade-api and your account plan. You can use the app without an API token.
Before starting the server, set these environment variables locally with your real values; do not commit or share them:
PowerShell:
```
$env:GROWW_OWNER_EMAIL="your-local-signup-email@example.com"
$env:GROWW_ACCESS_TOKEN="YOUR_LOCAL_TOKEN"
.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```
Mac/Linux: export the same variables. Sign in as the configured owner, Portfolio > Preview Groww > review rows > confirm import. Only positive demat stock holdings are imported. No live marks, mutual funds, derivative positions, funds or trades are retrieved. API integration is implemented against documentation but not live tested because no account token was supplied.

## Research methodology
- Features are trailing price returns, moving-average distances, RSI, volatility, candle range and volume ratio. Logistic regression with standardized features is an interpretable baseline, not necessarily a superior model. Score is uncalibrated.
- Labels measure close at horizon from next session's open. Walk-forward test windows do not overlap. Training uses only labels available on or before each forecast time; model refits periodically.
- Strategy test uses long entry if score >=0.60, otherwise cash, fixed assumed round-trip expenses; always-long baseline uses same windows and costs. No short execution is simulated. It is not a full market-index benchmark, taxes/margin simulator or live trade fill approximation.
- A research signal is withheld unless there are at least 30 test windows, Brier score improves over the neutral .5 baseline, strategy beats same-instrument always-long baseline and has positive test return. Stale data (>7 calendar days) and synthetic/demo sources disable signals. This is a screening gate, not independent validation. Low score flags a review, not a tested sell strategy.
- Do not use this generic OHLCV model for options pricing, futures rolling, leveraged margin, illiquid assets, mutual fund NAV execution or intraday trades. V1 can track these asset classes as manually marked records; use separate asset-aware models in future.
- Adjust corporate actions and validate exchange calendar, symbol identity and coverage outside the tool. Source labels are user claims, not authenticated data; nothing here ensures all listed securities or delisted securities are available.
- No automatic buy/sell, orders, advisory claims, background updates, guaranteed profits, or current quote service.

## Security and storage
Local only: the default startup binds 127.0.0.1. Passwords use salted PBKDF2-HMAC-SHA256, random hashed session tokens, HttpOnly SameSite cookies, origin checks, per-account access filtering, and simple in-memory authentication throttling. SQLite is not encrypted at rest. Back up data/finmate.sqlite3 while the server is stopped and protect it with OS permissions. Never expose this server to the internet as-is; public hosting requires TLS/FINMATE_HTTPS=1, security review, managed auth/recovery, stronger rate controls, encrypted secrets, and monitoring. For a personal computer only.
Set FINMATE_DB to a different path if desired. No credentials or user records are included in the ZIP.

## Test
```
python -m pip install httpx
python -m unittest discover -s tests -v
```
Tests use temporary databases and synthetic candles, not real money or actual brokerage data.

## Next releases
V2: verified market-data ingestion with freshness and symbol/corporate-action validation; asset-specific fundamentals, news and risk. V3: rolling prediction outcome journal, calibration, benchmark synchronization and independent out-of-sample evaluation. V4: optional LLM tool routing and scheduled agents with audit logs, paper portfolio and alerts. All broker write functionality remains off until separately reviewed.

Optional browser smoke test: install Playwright locally (`npm install --no-save playwright`, then `npx playwright install chromium`), start FinMate on port 8000 using a throwaway database, run `node tests/browser_smoke.cjs`. The test creates a local test account and fake position. API tests passed in the build environment; browser execution could not be completed there because the Chromium executable was absent.

## V9: Personal automation completion
Use **Data & paper automation** to opt into bounded daily refreshes for already-linked Upstox datasets, an isolated virtual strategy and generic Telegram notifications. The strategy defaults to disabled, has a separate fixed virtual cash account, requires fresh eligible research and unmodified historical inputs, and limits simulated allocations and open positions. It simulates entries and horizon exits using subsequent completed daily observations, never real orders. See [release guide](RELEASE_GUIDE.md) for constraints and deployment checks.

## V10 personal release candidate

The **Instrument catalog & readiness** page downloads and searches official Upstox BOD exchange records, registers selected instruments without overwriting existing aliases, and supports descriptive mutual-fund NAV history. The application still intentionally does not place live orders. Provider entitlements and historical data quality must be verified against your own account.

Before exposing a private instance, provision your owner and run the local deployment preflight:

```sh
docker compose run --rm fincap python manage.py owner YOUR_EMAIL
docker compose run --rm fincap python preflight.py
docker compose up -d
```

The preflight reports no secrets and exits nonzero on missing required private deployment configuration. A green preflight is not a TLS/security or provider-access certification. See RELEASE_GUIDE.md.

## V11: critical 14-stage AI research pipeline
The original ten stages are joined by market regime detection, independent quantitative challenger, prospective learning/drift monitor, and master orchestrator. The same policy governs manual and scheduled research. All gates must pass before a **positive research candidate** is produced, and V11-authorized jobs alone can create or settle new automated virtual entries. The optional local language model explains evidence; it cannot override the policy.

For prospective daily forecasts, link and regularly refresh the official Nifty 50 index (NSE_INDEX|Nifty 50), choose a pre-market weekday schedule (default 08:15 IST) and enable provider context. Existing schedules are preserved and should be reviewed manually. Collect at least 30 nonoverlapping forward observations per symbol/horizon/model. Until then, research reports and raw scores still appear, but the challenger/orchestrator may intentionally abstain. No automated model promotion, real-money execution or promise of predictive accuracy.
