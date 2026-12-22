# FinCap V3 — personal agent research workstation

V3 extends V1 and V2 in place. Your existing local SQLite accounts, holdings, watchlists, forecasts and virtual trades remain intact; new tables are created automatically. **Back up the data directory with the server stopped before replacing source files.** No credentials or private data are committed to GitHub.

## Run now (Windows)

1. Clone/pull the main branch or extract the GitHub Download ZIP. Install Python 3.11 or 3.12.
2. Keep your previous local data folder if upgrading. Double-click start_windows.bat. This installs dependencies and starts the private server at http://127.0.0.1:8000.
3. Sign in. Use Data connection or Market data to populate data; for testing without any broker account, import examples/synthetic_v3_daily.csv under a unique symbol DEMO3, asset class Equity, **source Synthetic V3 demo**. The example is not market data; the candidate gate blocks it.
4. Open Agent command center. Select up to 8 instruments, horizon and assumed round-trip cost. Queue job, then open the job and watch its persistent agent events. View detailed evidence cards after completion.
5. Use Forecast journal to reconcile pending outcomes after importing or refreshing more completed candles. Paper trading remains separate and only records manually confirmed hypothetical fills.
6. Automation lets you schedule one weekday job per account per IST calendar date, after a selected time. The local server and computer must stay running. On starting the server later the same weekday, the worker catches up once. Weekends are skipped; exchange holidays are not independently checked. Pause future jobs at any time, and cancel queued jobs. Running jobs finish; interrupted jobs may be marked failed after a two-hour timeout. No trades are placed automatically.

## Real Indian data

The existing Groww integration only retrieves stock holdings via the official read-only endpoint. No trade endpoints. To fetch history, instrument details, fundamentals and news, use an Upstox account and its free read-only Analytics Token. See V2_GUIDE.md and https://upstox.com/developer/api-documentation/analytics-token/. The provider's market data is only for your private use (https://upstox.com/developer/api-documentation/api-usage-policy/). Never publish the local database or share credentials.

From the project directory, after initial dependency setup, set these in your own PowerShell session and start the server:

```powershell
$env:UPSTOX_OWNER_EMAIL = "your-local-signup-email"
$env:UPSTOX_ACCESS_TOKEN = "your-own-private-token"
$env:GROWW_OWNER_EMAIL = "your-local-signup-email"
$env:GROWW_ACCESS_TOKEN = "your-own-private-groww-token"
.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Groww variables are optional. Only configured owner accounts can perform requests; no token is returned to UI or stored in SQLite. Use manual CSV instead if you do not have provider access. Fetch history and classify each instrument before queuing it. Today’s potentially incomplete candle is excluded from linked data. Provider actions may fail by account entitlement, instrument or rate limit; detailed errors are visible. Do not enter credentials into chat or commit config files.

## Ten agent stages

1. Market data — check source, dates, incomplete or stale candles, class, major calendar gaps, refresh status; actual exchange calendar and corporate-action verification remain manual.
2. Technical analysis — moving averages, simple RSI, historical return, annualized volatility, volume ratio. These are descriptive.
3. Fundamental research — documented provider ratios vs sector; current point-in-time history not available, so excluded from forecasts.
4. News intelligence — provider headlines, summaries, timestamps, source links; missing news is marked unavailable.
5. Headline tone — transparent phrase matching including positive/negative wording, mixed/unknown classifications. No claim of robust sentiment detection or numeric sentiment probability. Not fed into historical ML.
6. Prediction — new fixed equal-weight logistic + shallow gradient-boosting ensemble. Independent chronological training, calibration and untouched holdout with purged boundaries and non-overlapping test windows.
7. Validation — calibration reliability bins, Brier versus training-prevalence and neutral baseline, directional accuracy, strategy/baseline returns, drawdown and test count. If evidence gate fails, no research candidate. Logs predictions with model version and reconciles later outcomes using unchanged data prefix and post-issue entry.
8. Portfolio risk — marked cash assets, concentration, stale/missing marks, derivative marked price exposure and price P&L; explicitly not margin requirements, maximum loss, Greeks or leverage modeling.
9. Decision review — deterministic gate requiring data freshness, classification, complete current contextual evidence, independent holdout edge, no configured portfolio flags. Even passing gates produce only a research candidate for human review. No automatic allocation, orders, entry/exit targets or guarantees.
10. Report — consolidates an auditable evidence report and marks unavailable evidence. Stored locally, visible only to the account owner.

### Prediction methodology

V3 ensemble forecasts the sign of next-open to horizon-close return. Separate historical training, sigmoid calibration and untouched test segments. Candidate threshold fixed at 0.60. Always-long benchmark uses same windows and expense assumption. The model is static relative to the holdout and is not secretly retrained on it. Calibration quality can deteriorate. At least 30 calibration and 30 test windows, two-class fitting periods and sufficient observations are required. At longer horizons (especially 20/60 sessions) available provider history may not be sufficient; the engine intentionally refuses to invent a score. Long-term fundamental fair value is not implemented.

V2 logistic research tools remain available for comparison under Research lab / Market scanner; their scores are uncalibrated. Journal now labels each model version. Stock/ETF/index daily series can be researched; only equity and ETF qualify as directional research candidates. Derivatives/commodities and mutual funds can be tracked, but options valuation, contract rolling, NAV execution, margin and instrument-specific prediction models are not implemented. No precise future prices, stop-loss or order instructions. Historical performance and even calibrated probabilities do not guarantee anything in future. Cost assumptions exclude tax and unmodeled slippage; missing corporate actions, missing sessions and changes in data adjustment can invalidate results.

## Optional local language model (no paid LLM)

All deterministic agents work without an LLM. AI research companion can show stored evidence summaries for free. For free-form questions, install Ollama on your own computer (https://ollama.com/), choose an already installed **local** model appropriate to your RAM and storage, disable Ollama cloud services using its local configuration, and start Ollama. Model downloads may be large and require internet. No model is bundled here. You can check installed models using ollama list. For example, set the exact model ID from that list:

```powershell
$env:FINCAP_OLLAMA_MODEL = "YOUR_LOCAL_MODEL_ID"
```

Restart FinCap in the same shell. Open AI research companion, select a completed job, ask a question and optionally enable local Ollama. FinCap connects only to http://127.0.0.1:11434/api/generate, does not use paid cloud APIs, and rejects model IDs containing cloud; ensure the installed model itself is local. The model receives a bounded copy of the chosen report, not credentials, and has no external tools. Its response is marked unverified; it cannot override the deterministic decision, execute trades, or change data. News text is treated as untrusted evidence. If the model is unavailable, the deterministic report still works.

## Worker and testing

Default startup launches a single local background worker. Set FINCAP_SCHEDULER=0 only if you deliberately want to disable it (queued jobs then remain pending). Do not expose this app to the internet or run multiple server workers. Keep backups and OS access controls. SQLite remains unencrypted.

```
python -m pip install httpx
python -m unittest discover -s tests -v
```

Tests verify account isolation, paper ledger limits, mocked provider calls, forecast deduplication and revision invalidation, ensemble time separation, agent workflow execution, actual lifespan worker queue processing, schedule deduplication and cancellation, and optional AI response via mocked model. Real authenticated provider/Ollama calls have not been executed because no credentials/local model were supplied. JavaScript syntax checked; full interactive browser test could not be run due to missing Chromium executable.

## Known limitations and next priorities

No verified live provider session, no full Nifty 500 ingestion, no options Greeks or asset-specific futures/NAV models, no paper automatic execution, no trade execution, no model accuracy claim on real markets, no externally hosted platform, no notification channel. A personal-use automation platform is implemented, but do not use it as an independently validated investment adviser. Establish an audited, prospective model track record on legally sourced data, validate corporate actions and independent index benchmarks, and test live provider connections before relying on any research signal.
