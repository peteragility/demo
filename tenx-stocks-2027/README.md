# tenx-stocks-2027 — 10x-in-a-year study + 2027 watchlist

`index.html` is self-contained. The historical table is static HTML; the per-year chart is progressive enhancement from the embedded JSON (`<script type="application/json" id="ev">`).

## Data pipeline (all public)
1. Universe: Nasdaq Trader symbol directory (`nasdaqlisted.txt`, `otherlisted.txt`) → 5,655 common stocks.
2. Market cap / volume: Yahoo Finance `v7/finance/quote` (needs cookie + crumb; use a plain `Mozilla/5.0` User-Agent — a full Chrome UA gets 429). Filter: EQUITY, mcap ≥ $500M, price ≥ $1 → 3,031 tickers.
3. Prices: Yahoo Finance `v8/finance/chart?range=12y&interval=1mo` adjusted close.
4. Event definition: previous-year December close → highest monthly close in the year ≥ 5x, base price ≥ $1 (124 events, 23 of them ≥ 10x).
5. 2027 candidates: issuer releases, SEC EDGAR, FDA PDUFA dates, NRC documents; market caps via stockanalysis.com (17 Dec 2026 close).

Scripts used for the snapshot live in `~/.hermes/cache/scratch/tenx_fetch.py`, `tenx_analyze2.py`, `tenx_build.py` (not in the repo — regenerate the JSON block and the static table if refreshing).

## Revalidate
- Rerun the pipeline, rebuild `events` JSON and the `<tbody>` rows under `#tbl`, update the KPI numbers and the pick cards (prices as of the new date).
- `node scripts/check-site.mjs && node --test tests/*.test.cjs`, then the 320/390/1440 px overflow probe.
