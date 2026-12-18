# hk-property-trend — 香港住宅樓價 20 年走勢

`index.html` is self-contained (inline CSS/JS, embedded `site.json` snapshot in a `<script type="application/json">`).

## Data source (official open data)
Rating and Valuation Department (差餉物業估價署) via DATA.GOV.HK, dataset `hk-rvd-tsinfo_rvd-property-market-statistics`:

| Embedded key | CSV | Content |
|---|---|---|
| `pxMonths` / `px` | 1.4M.csv | Price indices by class, territory-wide, 1993– |
| `avgMonths` / `avg` | 1.2M.csv | Average prices by class × region (HK / Kowloon / NT), 1999– |
| `rentMonths` / `rent` | 1.3M.csv | Rental indices, 1993– |
| `sales` | 7.3.csv | Primary/secondary sale & purchase agreements (count, HK$M), 2002– |

Snapshot: December 2026, data to October 2026. 18-district long-run price series is not published as open data, hence region-level only.

## Revalidate / refresh
1. Download the four CSVs from `https://www.rvd.gov.hk/en/publications/property_market_statistics.html` (or via the CKAN API `package_show` for the dataset above).
2. Rebuild the JSON block inside `index.html` (`<script type="application/json" id="data">`): keep the key names above; months are `MM-YYYY`, nulls allowed.
3. Update the static KPI cards and the snapshot table (`<section id="table">`) — those are hard-coded so the page stays complete with JS off.
4. Run `node scripts/check-site.mjs && node --test tests/*.test.cjs`, then a 320/390/1440 px overflow probe.
