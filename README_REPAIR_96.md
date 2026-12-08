# Guidance repair and independent opportunity research

This is an overlay on the existing repository. Existing thresholds, watchlist, brokers, trial budget and schedules are preserved. No order route is added.

## Guidance validation

`dynamic_earnings_92.py` publishes each issuer's guidance status at the report timestamp. The target period remains active through its stated end date, then expires. Expired guidance is retained as a source record, excluded from forward coverage and explicitly flagged. No replacement forecast is invented.

`verify_outputs_95.py` recomputes eligibility and active scenarios from the selected primary evidence, period records, currency/share reconciliation and sector policy. It checks the reported source, EPS, currency, scenarios and assumptions. Active eligible guidance cannot disappear silently. Expired or ineligible guidance cannot remain a forward model. There is no fixed minimum number of forward models. Historical financial and session timestamp checks remain in force.

## Independent publication

The `fresh_opportunities` job in the existing discovery workflow runs without a dependency on the comprehensive discovery/valuation job. It publishes and verifies its own bounded files. Failure to finish comprehensive financial research cannot prevent fresh opportunity publication.

Read `reports/opportunities/manifest.json` at one commit SHA, then fetch its paths at that SHA and verify hashes. Every file is below 100,000 bytes; larger collections use indexed parts. Main outputs are the independent 14-day and 30-day calendars, global discovery, fast-entry research, sector research and missed-opportunity process audits. Source failures are explicit; regional coverage is sampled and incomplete. A failed feed never means no events.

ClinicalTrials.gov Phase III primary completion dates are registry milestones, often estimates. They are not promised topline readouts or FDA decisions. FDA calendar meetings are not approval dates. Reviewed issuer PDUFA targets remain targets and require checking for extensions or early decisions. `settings/catalyst_events_96.json` stores the primary event facts, source dates and review provenance; no guessed day is assigned to quarter-only guidance.

## Fast-entry research

The fast research queue accepts discovered names and reviewed upcoming issuer events independently of valuation completeness. A name needs a recent reconciled primary packet, exact listing identity, cash runway/financing review, dilution review, confirmed catalyst, downside review, a quote at most 15 minutes old, positive price, at least 150,000 daily dollar volume and a reviewed spread no wider than 1 percent before it reaches human research review. Passing is not a buy signal or an executable entry limit.

Optional reviewed packets belong in `settings/fast_entry_packets_96.json` under `companies[TICKER]`. Each uses the existing primary evidence envelope: issuer, HTTPS source_url, accession_or_document_id, as_of, published_at, review_status PRIMARY_DOCUMENT_FIELDS_RECONCILED, facts, and facts_sha256 (SHA-256 of json.dumps(facts, sort_keys=True)). Required facts include ticker, cash_runway_months and the Boolean fields dilution_reviewed, catalyst_confirmed and downside_reviewed. Missing facts remain blockers.

## Sector models

`sector_models_96.py` adds bank residual income, REIT common AFFO, resource project NAV, biotech risk-adjusted program NPV, and mid-cycle operating earnings scenarios. Model parameters are explicit research assumptions. Inputs must be dated primary packets with a reconciled currency and listed common-equivalent share basis. Unverified debt, project economics, development funding or shares cannot default to zero.

Optional `settings/sector_packets_96.json` has `companies[TICKER] = {method: METHOD_NAME, evidence: PRIMARY_ENVELOPE}`. Required economic fields are published in `sector_research.json` and in `sector_models_96.REQUIRED`. No reviewed issuer packets were invented to populate these models. Missing specialist evidence remains null, and these research overlays do not increase historical supported coverage or overwrite existing entries.

## SMMT and NVDA audits

The audits preserve issuer source context and conservative pre-event cutoffs, inspect actual Git report blobs, and reject snapshots observed or committed after the cutoff. SMMT was outside the fixed watchlist and the discovery registry at inspection. NVDA was monitored. The sources establish available catalyst context, not that the system detected it before the event.

No archived eligible pre-event dynamic snapshot or contemporaneous executable bid/ask/decision record was recovered for the selected cutoffs. Consequently the outputs explicitly state POINT_IN_TIME_EVIDENCE_GAP. A missed executable buy, entry price or missed profit cannot be faithfully reconstructed. The corrective pathway is independent event research with explicit financing, dilution, downside and quote checks.

## Verification

Run `python -m unittest discover -s tests -q`. Rebuild the ordinary scan/weekly reports through their existing workflows. Run `python verify_outputs_95.py --mode scan` or `--mode weekly` after generating the corresponding dynamic report. Run `python opportunity_research_96.py` independently. After publication, run `python verify_opportunities_96.py --ref COMMIT_SHA` and the existing `verify_reporting_bridge_api.py` against the same SHA.

Broker preferences remain Webull and Kraken with an AUD 1,000 trial. Research outputs produce zero orders. The six daily reviews and external hourly emergency alert task are unchanged.
