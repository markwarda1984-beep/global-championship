# Operational coverage and execution follow-up
All discovered records remain screened and in the full denominator; instrument-type metrics do not replace the full denominator. Preferred aliases are narrowly constrained to exchange directory preferred series. Non-equities remain monitoring-only. Stale open-session data can be less than 24h old; both measures remain explicit. Individual stale retries rotate within a bounded budget. No fake freshness, no orders.

## External access
- FDA official dated HTML, Federal Register and corrected PR Newswire health feed complement RSS. These are leads, not verified PDUFA dates.
- Public social search results are indexed leads, not direct forum access. Reddit requires approved OAuth; Stocktwits and X access is subject to their permissions. Do not bypass access controls.
- Webull Australia OpenAPI market data: https://developer.webull.com.au/apis/docs/market-data-api/getting-started/ . Approved App Key/Secret and market data subscription required; US equity/ETF coverage only. No credentials or trading permissions should be added to the repo. No automated order endpoints. Until approved data access is available, use timestamped market references plus a manual Webull bid/ask/fees/limit check.
- Kraken public order book is not an account preview. Verify fee tier, available capital and actual limit manually.
- Alert event IDs may be compared with saved task result text. A produced alert is not proof of push notification delivery or user read receipt. Do not fabricate historical receipts.
- 99% literal 24h cannot be guaranteed in closed or thin markets. Missing, untimestamped, stale and unknown calendar rows remain reported.
