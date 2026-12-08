# Measured global expansion (9.7)

This is additive to the original 200-stock scanner. `watchlist.csv`, entry thresholds,
existing evidence, broker preferences, original workflows and automations are preserved.
No orders or paid subscriptions are introduced.

`python global_expansion_97.py --budget-seconds 900` reads real Nasdaq Trader,
SEC exchange and ASX directories. It selects 2,000 equities, preserving the original
200, prioritising existing discovery candidates and biotechnology/emerging-industry
research pointers, provider-classified biotechnology and microcap quotas, and rotating across listing exchanges. Directory securities include
ETFs; active selection excludes directory-identified ETFs. A directory name is not proof
of microcap status, liquidity or investability. Free Nasdaq screener metadata supplies country, industry and market-cap pointers where available; its untimestamped last-sale fields never count as fresh quotes. Unknown sectors and issuer domiciles
remain UNKNOWN. Exchange and domicile must not be conflated.

Quotes use batched Yahoo Spark, two Yahoo chart hosts an independent Stooq daily
fallback and a final Nasdaq screener last-sale snapshot fallback. Untimestamped snapshots
count as prices available, never as timestamped or fresh quotes; these counts are separate. Persisted caches, four-worker concurrency, bounded runtime and HTTP 403/429
cooldowns limit pressure on free providers. Retry-After is respected when numeric.
Directory cache fallback is counted; daily fallback dates are never invented into
intraday timestamps. Quote success and literal 24-hour freshness have separate
numerators with the entire selected screen as denominator. Closed markets may have
valid but older prices. All failed/budget-limited attempts remain visible.

`reports/global/coverage.json` reports actual counts, request/cache telemetry, failures,
country, exchange, sector and provider coverage. 99% is a target, not an asserted result.
A bounded local capacity test and a full 900-second Actions test can differ by host,
provider limits and market session. Inspect each run's actual metrics.

The 500-company detailed research view includes all original 200 and preserves their
existing financial models. New rows receive explicit financial triage and bounded SEC primary-statement retrieval with missing
inputs. Previously retrieved primary series survive provider failures with their original observation timestamps. A larger research scope does not create supported valuations. Primary issuer
statements, reconciled shares/currency and sector-specific inputs are still required.
The report separately counts existing research and newly supported valuations.

The existing independent catalyst collector now covers 14, 30 and 90 days. Material
fresh leads continue into the existing urgent research queue without waiting for this
screen or comprehensive valuation. Trial primary completion estimates remain distinct
from readouts; FDA meetings remain distinct from approval/PDUFA decisions. Sources
are bounded samples, not exhaustive calendars.

All global report files are below 100 KB, with stable indexes and numbered chunks.
The original bridge manifest points to the additive global manifest. Consumers should
pin one commit SHA and verify file lengths and hashes. `python verify_global_97.py`
validates every chunk, original-200 preservation and measured numerators; its
`--published-ref SHA` mode retrieves the actual GitHub Contents API files.

`global-expansion.yml` runs independently six times daily, tests, measures, publishes,
and checks the exact published commit through the API. It does not alter the six
existing reviews or hourly emergency alerts. Cached inputs do not establish fresh
prices unless the underlying provider timestamp passes the freshness measurement.
