# FinCap V2: personal research workstation

The V1 build has been extended in place. Existing V1 accounts, holdings, watchlists, history and preferences remain in the existing SQLite database. New tables are created automatically. Back up data/finmate.sqlite3 with the server stopped before updating. Data already imported in V1 is unclassified until re-imported with its asset class; use a new alias if the provider or class changes.

## Start on Windows

1. Pull or download the main branch. Install Python 3.11/3.12 if necessary.
2. If you already have an account, keep your old `data` folder. Never copy it into a public repository.
3. Double-click `start_windows.bat` to install/update dependencies. Open http://127.0.0.1:8000.
4. Create a local account, or use the existing one. Keep the server bound to localhost.

## Free market data, separate from your real broker

Groww remains your real broker. FinCap does not purchase, sell or place orders. Groww free trial excludes live and historical data; its optional read-only holding import remains available.

For free historical data, instrument search, company ratios and recent news, use Upstox's free **read-only Analytics Token** (https://upstox.com/developer/api-documentation/analytics-token/). An Upstox account and provider access are required. Generate the token yourself in Developer Apps > Analytics. Never send the token in chat or commit it. The provider policy permits private use only (https://upstox.com/developer/api-documentation/api-usage-policy/). This application is not a public data service.

After the first installation, stop FinCap, then start it in PowerShell from the project folder:

```powershell
$env:UPSTOX_OWNER_EMAIL = "your-local-finmate-signup-email"
$env:UPSTOX_ACCESS_TOKEN = "your-private-analytics-token"
.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Only the configured local account can use the provider token. Environment variables are not stored in the DB or sent to the frontend. Keep secrets in your local shell or an OS secret manager, not a shared file. The variables must be set again when opening a new PowerShell session. Use the same optional GROWW_OWNER_EMAIL and GROWW_ACCESS_TOKEN variables as in the V1 guide if desired. No token means CSV import still works.

Open **Data connection**. Search by stock name or symbol (the provider's instrument-search API is beta), select the official instrument key, review alias and class (ETF must be chosen manually as ETF), and choose start date. Fetches daily candles through yesterday, explicitly avoiding partial today candles. A linked symbol may be refreshed, but not repurposed for a new instrument/key/class/starting date; choose another alias. Existing CSV aliases cannot be overwritten by linked provider history and vice versa. A batch refresh processes at most 12 linked datasets; requests are sequential and report per-symbol errors. There is no fixed Nifty 500 universe or bulk auto scanning.

Provider endpoints used (GET only):
- https://upstox.com/developer/api-documentation/instrument-search/
- https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/
- https://upstox.com/developer/api-documentation/get-key-ratios/
- https://upstox.com/developer/api-documentation/get-news/

## Day-to-day workflow

1. Import holdings from Groww or manually. Add current, dated marks.
2. Connect or import classified equity/ETF datasets. The model cannot generate derivatives or mutual-fund forecasts. Indices can be researched but are not trading candidates.
3. Open **Research workflow**, select up to 12 instruments, choose horizon and expense assumption. Optionally refresh linked datasets. It runs the data agent, reconciles pending forecast outcomes, runs the historical baseline, and reports portfolio risk flags.
4. **Company research** fetches actual company ratio values versus sector values plus recent provider news with article links. No sentiment score is invented; news and fundamentals are separate context, not ML input.
5. **Market scanner** lets you evaluate selected instruments together; it is not a market-wide ranking, financial advice, or an automatic trading bot.
6. **Forecast journal** records the first model output per user, instrument, model version, date and horizon. Reconcile after new completed candles arrive. Pending results are resolved only if first observed session open is later than issue time and the input prefix has not changed. Past tests, stale/demo data and retrospective entries are excluded from forward accuracy. Special sessions, missing sessions, restatements and corporate actions require manual verification. Results are directional only, not net P&L.
7. **Paper trading** initializes virtual cash once, records user-confirmed hypothetical fills at a supplied price and per-side fee, tracks average cost in integer paise, prohibits overselling/negative cash/shorts, and calculates realized P&L. Historical closes may provide marks if recent; these are not live quotes. No automatic simulated fills, dividends, taxes, contract rolls or margin accounting.
8. **Financial friend** remains a local rule-based assistant. V2 workflow is deterministic orchestration, not an LLM or always-on agent.

## Validation and limitations
- A passing in-sample or backtest gate never proves future performance. Model score is not calibrated and no guaranteed accuracy is provided. No automatic financial orders. The logistic baseline is unchanged in V2, with additional classification and freshness gating. Provider history adjustment status is unverified; validate corporate actions and exchange calendars yourself.
- Provider response schemas and authorization errors are tested locally with mocks, **not authenticated Upstox/Groww live data**, because no token has been supplied. Market-data availability varies per account/instrument.
- Paper-trading data and manual prices are synthetic/simulated unless independently verified. Only equity and ETF cash positions are supported for paper trading.
- No unattended background scheduler, option valuation model, automated rebalancing, long-term fundamental valuation model, generative LLM, push alerts, or public hosting. These require additional testing and integration.
- API tests are in tests/test_finmate.py, with user isolation, invalid data rejection, mocked provider connection, paper account bounds, forecast deduplication and retrospective invalidation. Run `python -m pip install httpx` then `python -m unittest discover -s tests -v`.
- JavaScript syntax checked; rendering/browser smoke test not completed in the build environment (no Chromium executable).
