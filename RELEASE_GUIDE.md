# FinCap V4–V8 release candidate

This release extends the existing V1–V3 local database in place. The scope is a **private, personal research and paper-trading workstation**. It is a deployable candidate, not a certified trading platform, not a promise of exact predictions, and not a public financial data service. No broker order endpoint is implemented. Keep real execution manual in Groww.

## Start locally now

1. Back up your existing `data/finmate.sqlite3` using `python manage.py backup backups/pre-v8.sqlite3`, or stop the old app and copy the entire data directory. Restore only with the application stopped; never overwrite your only copy. Backups contain sensitive financial records and MFA credentials.
2. Pull the main branch. On Windows run start_windows.bat; on macOS/Linux run start.sh. Visit http://127.0.0.1:8000.
3. Configure your private Upstox Analytics Token and owner email in the launch shell (see V2_GUIDE.md). It is free and read-only, but the account and provider data rights are required. Groww holdings preview remains optional. To turn on MFA, Operations & security > generate secret > enter it in your personal TOTP authenticator > confirm fresh code. Keep the current recovery method available.
4. Data connection and Market terminal: import legally sourced instrument master CSV (examples/universe_template.csv is illustrative; expand using the provider's official instrument file/search). Queue selected historical downloads, then inspect data quality and corporate actions. The provider snapshot quote arrival time is not a trade timestamp. Data refresh is durable and one task at a time, up to 100 per request; retry failures manually. No WebSocket live feed or pre-populated Nifty 500 list is bundled.
5. Agent command center schedules V3 ten-agent research per selected group; large price jumps/gaps block quality gate. Asset intelligence adds independent common-date benchmark comparison and price-return analytics, model outcome audit, Black–Scholes scenario pricing/Greeks, futures basis, DCF sensitivity, macro point-in-time entries, sector aggregates and hypothetical inverse-volatility allocation. Macro, FII/DII, FCF and assumptions must be entered from verified sources; not auto-ingested. NAVs can be imported as consistently defined daily series, not executable intraday prices or a validated fund model. Source claims and corporate-action adjustments are not independently verified.
6. Investment ledger is separate from the simple holdings snapshot: record deposits, actual buy/sell, withdrawals, dividends and fees with unique references. FIFO and cash replay reject negative balance or overselling. Reconcile with the manually entered or Groww preview snapshot. XIRR uses available recent marked positions; absent/stale marks suppress total equity/XIRR. This is not broker-certified P&L or tax reporting. Corporate-action ledger adjustments and direct broker transaction sync are not implemented.
7. Paper trading: initialize the existing virtual account. Virtual orders adds an explicit prospective order ticket. A worker reconciles each pending order when later completed candles appear. Simulated fill = next observed post-issue regular session's open ± user slippage, fees, conservative 1% observed-volume cap, available cash and units. No real fills, no leverage, no options execution, no partial fills or exchange-verified special session handling. Revisions invalidate pending orders. No automated strategy-to-order submission; the worker executes only confirmed **virtual** requests. V2 manual paper fills remain recorded separately in shared virtual funds.
8. Operations & security shows job counts, security events, local notification inbox and MFA/password tools. Worker runs only while the local server is alive. No automatic external Telegram/email notifications.

## Private Docker deployment candidate

Docker runs a single non-root application process with a persistent SQLite named volume, readonly container filesystem, local port binding, health checks, and no capabilities. It has **not been built/run in the current build environment**, because Docker is unavailable there. Use the steps below on the target host. Keep app private; do not deploy as public multi-user service with your personal API token.

1. Copy `.env.example` to `.env`; fill only your local secrets. Do not commit or send the file. For laptop Docker use defaults (private mode 0, no HTTPS). Run:
   ```sh
   docker compose build
   docker compose up -d
   docker compose ps
   ```
   Open http://127.0.0.1:8000. Optional Ollama's localhost endpoint inside the Docker container does not reach your host model by default; use the native server for local model inference until you configure a trusted isolated local model network.
2. For a real private HTTPS deployment use a trusted host with DNS, reverse proxy, firewall and protected data volume. Set in `.env`:
   ```dotenv
   FINCAP_PRIVATE_MODE=1
   FINMATE_HTTPS=1
   FINCAP_PUBLIC_ORIGIN=https://your-real-domain
   FINCAP_OWNER_EMAIL=your-private-email
   ```
   The domain must be the exact HTTPS origin. Before starting the app, create/recover the owner from the host:
   ```sh
   docker compose run --rm fincap python manage.py owner your-private-email
   ```
   Set a strong password and enroll TOTP in the terminal. Do not share the printed secret. This command requires trusted host access, deletes old sessions and enables MFA. Private deployment rejects public signup and other email logins; owner MFA is required. Restart the app:
   ```sh
   docker compose up -d
   ```
   Configure an HTTPS reverse proxy on the host (deploy/Caddyfile.example is an example; adapt and verify independently). Do not publish the backend port on the internet. Proxy caps HTTP request size; firewall limits administration. Health check is local and exposes no personal data. Secure cookies and HSTS are enabled in private mode. A private owner may only disable/recover MFA via trusted local management.
3. Backup from the running container (SQLite online backup, integrity check, new destination only):
   ```sh
   docker compose exec fincap python manage.py backup /app/data/verified-backup.sqlite3
   docker compose cp fincap:/app/data/verified-backup.sqlite3 ./verified-backup.sqlite3
   ```
   Encrypt and store the backup outside the repository. To restore, stop the app, retain current database and WAL separately, replace with validated backup in the volume using trusted local administration, then restart. Test restore on a disposable environment before real migration.
4. Single-process design only. SQLite WAL, persistent queues, conservative provider access and bounded batch sizes suit personal/local use, not a multi-tenant institutional workload. Upgrade to managed storage/job infrastructure before scaling. TOTP secrets and financial records reside in SQLite, not encrypted at app level. Use OS/disk encryption and restricted permissions. No independent security penetration test yet.

## Test and release gate

Run `python -m pip install -r requirements.txt httpx` and `sh scripts/check.sh` (or equivalent separate unittest and Node syntax checks). GitHub CI config runs checks and Docker build if allowed by repository workflow permissions; a workflow run must actually pass on GitHub before treating container build as verified. Current local checks exercise account isolation, V3 worker/schedule, queued fake provider history/quotes/chain/actions, option and DCF math, point-in-time macro observations, FIFO ledger and paper order settlement, MFA and replay rejection. Provider calls are mocked, not authenticated against your accounts. Full Chromium/browser interaction and Docker running are not verified in this environment.

### Checklist before relying on the platform
- [ ] Test target-host HTTPS, owner enrollment, session restrictions, backup and restore.
- [ ] Configure and verify actual market-data credentials against your account.
- [ ] Verify adjusted OHLCV, actual exchange sessions, symbol identity, fundamental publication dates and legitimate source coverage.
- [ ] Test realistic paper fills, liquidity, expenses and failure handling; model auditor must accumulate true prospective forecasts.
- [ ] Assess independent benchmark and calibration on real samples; no prediction accuracy promise.
- [ ] Review broker/data licensing, security and recovery. Do not share Upstox private data; do not enable real order execution.
- [ ] Independently inspect all browser screens and worker behavior under load and outage.

This candidate implements functional parts across V4–V8, not every institutional or asset-specific feature. Remaining scope includes verified whole-market ingest and WebSocket streaming, complete point-in-time fundamentals and corporate-action adjustment, automated macro flows, derivative/NAV-specific predictive models, autonomous strategy-to-paper order generation, external notifications, real cash reconciliation, regulatory/tax-grade accounting, cloud operations and independent security audit. Neither real data performance nor production UAT can be completed without your target environment, provider account access and elapsed forward validation time.

## V9 operational additions
- Daily maintenance is opt-in, queues up to 30 already-linked Upstox datasets once per IST date after 08:00 and preserves each configured history start date. Inspect individual task failures in Market terminal; a queued task does not mean a successful refresh.
- The paper strategy starts disabled. Initialize once with virtual capital, a maximum of five positions, 1–10% capital cap per entry and a minimum score threshold. It uses only new completed positive research reports after activation, verified matching forecast hashes, an Upstox-linked source and all existing research gates. Simulated fills are prospective, at the first observed eligible daily open, with 10 bps slippage and 25 bps fees, volume and cash checks. Exit orders are prospective after the model horizon has elapsed; pausing cancels pending orders and freezes positions. No live execution, no actual broker account balance, no automatic stop-loss, no exchange-calendar guarantee.
- Optional Telegram notifications require the three server-only environment fields from .env.example, a private recipient and explicit UI consent. Only a generic workspace reminder is sent. No provider data, financial values or credentials are sent in messages. Delivery is at most one attempt per inbox event; uncertain outcomes are not automatically retried. No provider or Telegram credentials are included in code.
- Expanded GitHub Actions workflow performs a running-container readiness check and Chromium browser smoke flow, including virtual strategy enable/pause. Local unit tests use mocked data only.
- Whole-market instrument coverage, licensed live streaming, real-world predictive validation, automated adjusted fundamentals, derivative/NAV predictive models, external-service credential verification, target-host UAT and independent security audit remain deployment or research dependencies.

## V10 final personal release candidate
- Catalog: opt-in per-exchange BOD JSON download, capped compressed and expanded sizes, no redirects, atomic per-exchange replacement, paginated search, unique instrument keys, explicit cash-asset classification, contract expiry and lot metadata. Downloads only on explicit request. Catalog entries may omit suspended, unsupported or expired instruments and do not grant market-data entitlement. The user must select instruments before history is queued. Reference: https://upstox.com/developer/api-documentation/instruments/
- Mutual funds: import NAV as OHLC values equal to NAV and volume zero. Historical total and calendar-period returns, drawdown and annualized return (at least one year). No distribution adjustment, scheme-master sync, transaction tax calculation or predictive model.
- Historical import now rejects provider responses missing previously stored dates rather than silently truncating the series; explicit new aliases are appropriate for intentional alternate histories.
- Offline recovery copy: stop any app consuming the **destination** database. Run `python recovery.py /path/to/backup.sqlite3 /path/to/new-restored.sqlite3`. This creates a new private copy, validates integrity and foreign keys, clears sessions, disables scheduled automation, and cancels old pending/queued work to prevent replay. It never overwrites the current database. Test the new copy with FINMATE_DB pointed at it before switching a deployment's volume or database path. Backups contain private financial data and authenticator secrets; encrypt storage and never commit them.
- Run `python preflight.py` (or `docker compose run --rm fincap python preflight.py`) using private deployment environment after provisioning the owner. The script reports local configuration and exits 1 if any required check fails. Provider configuration is optional and actual credential validity, TLS, network, independent security review and real data validation remain separate checks.
- Release gate: local tests plus GitHub CI Docker runtime / Chromium smoke; verify the exact commit's CI result. No real trades or guaranteed forecasts. This is a free-first personal research application, not an institutional trading system. Actual provider data, coverage, optional external services and forward model results must be validated with the owner's credentials and elapsed observation time.

## V11: critical research agents and model governance
- **Market regime:** 121+ completed observations, trailing trend and 20-session annualized volatility compared with prior observed volatility distribution. Exceptionally large moves or high-volatility stress block candidates. A fresh date-aligned linked Nifty 50 provider series is mandatory for broad-market context. This is a descriptive proxy, not a validated systematic regime forecast.
- **Independent quantitative research:** fixed, regularized logistic challenger with separate return/skew/downside/overnight features, non-overlapping calibration and holdout windows aligned to the primary ensemble. Rejects weak baseline performance and material forecast disagreement. No holdout-driven ensemble weight selection.
- **Prospective learning and drift:** per instrument/horizon/model, rechecks the historical input hash, source identity, issuance before first observed session open, exact horizon and realized outcome. Deduplicates overlapping intervals, requires 30 verified prospective outcomes, compares Brier error with neutral baseline and flags recent degradation. Produces a model-review/retraining request, not an automatically promoted model. The primary ensemble is fitted chronologically for each research job; the audit does not learn from its own test outcomes.
- **Master orchestrator:** fail-closed, versioned policy checks all 11 evidence stages and requires an eligible positive research signal. Missing/stale/unavailable evidence blocks the candidate but not the report or forecast journal. V11-only verified orchestration is required for strategy entries; pre-V11 pending algorithmic buys are rejected, while existing virtual positions retain normal prospective exit handling.
- Default new schedule is 08:15 IST, allowing forecast issuance before the regular cash-market open when historical data is only available up to the previous completed session. Existing schedules are not changed. Special market sessions, source entitlement and timing still require verification. No guarantee of fills or returns.
- Test plan: synthetic regime shocks, separate chronological challenger, forward sample-size and drift gates, revised inputs, overlapping/retrospective rejection, current-policy strategy gates, 14-stage UI browser smoke and full existing regression suite.
