# Free snapshot monitor

Use a personal Google account with the same mailbox that receives alerts. No payment, broker login, GitHub token, server or paid API is required. This runs on Google's infrastructure only after installation.

1. Open [Monitor.gs](./Monitor.gs) in GitHub. Use Copy raw file. On Android, Chrome's Desktop site option helps.
2. Open [a new Google Apps Script project](https://script.google.com/home/projects/create). Replace the sample Code.gs text with the copied code and save.
3. Choose **install** in the function selector and press **Run** once. Review permissions for external data, the timer, your email address and sending mail. Only authorise your own reviewed project. No web deployment is needed.
4. Look for **Championship10 | Scanner | TEST** in the same mailbox. Check the pair counts and the stock batch. A test message alone does not establish feed health or prove that a downstream service received it. Check Executions after 5–10 minutes for a second scan. Review spam and notification settings. Running install again replaces the timer. Run **uninstall** to stop it.

## Coverage and boundaries

- Five-minute requested interval, subject to Google delays and [free quotas](https://developers.google.com/apps-script/guides/services/quotas). Each complete run uses up to 19 URL requests. A consumer account has a 90-minute daily trigger runtime allowance shared with other scripts. Check the dashboard for timeouts. If needed, change everyMinutes(5) to everyMinutes(10) and reinstall. Slower polling can miss moves.
- Kraken public USD OHLC for BTC, ETH and SOL. A research flag requires at least a 1% rise on the most recent completed five-minute bar and volume at least double the prior 20-bar average. These are adjustable heuristics. They react to moves and cannot forecast them.
- Rotates 15 files from the public main-branch stock report per run. A 247-file pass takes about 85 minutes without failures. Prices may be delayed by much longer. Quotes older than 24 hours are skipped. A provisional level can only prompt research. Validated rows require a supplied buy price, valuation method, fair value dated within 90 days and at least 10% upside at the limit. Verify currency and valuation independently. Unvalued stocks have no level alerts. No live equity feed, independent earnings model or filing feed is included.
- Mail goes only to the installing account. No automatic trading. Never use this as a stop loss. Twelve-hour per-symbol and signal-type cooldown, eight candidates per email and 24 emails per Sydney day. Counts reset at midnight. First mail of each day includes status. Failed batches retry once before rotating. Check Executions if mail stops. No expected data during an outage.
- No personal email address, credentials, holdings or limits should be committed here. Source changes require a fresh copy into Apps Script. For local regression tests from the repository root run `node free-monitor/test.cjs` with Node.js and the existing stock report. The tests use simulated external services and send no mail.
