# Extra SEC frames: weighted-average basic shares (non-dimensional total across classes) and public float.
import os, sys, time, urllib.request, urllib.error
outdir = sys.argv[1]
UA = {'User-Agent': 'TenxStudy/1.0', 'Accept-Encoding': 'identity'}
jobs = []
for y in range(2014, 2027):
    for q in (1, 2, 3):
        jobs.append(('us-gaap', 'WeightedAverageNumberOfSharesOutstandingBasic', 'shares', f'CY{y}Q{q}'))
    jobs.append(('us-gaap', 'WeightedAverageNumberOfSharesOutstandingBasic', 'shares', f'CY{y}'))
    jobs.append(('dei', 'EntityPublicFloat', 'USD', f'CY{y}Q2I'))
for tag in ('CashCashEquivalentsAndShortTermInvestments', 'ShortTermInvestments', 'MarketableSecuritiesCurrent', 'AvailableForSaleSecuritiesDebtSecuritiesCurrent'):
    jobs.append(('us-gaap', tag, 'USD', 'CY2026Q3I'))   # liquid funds for the 2027 funding gate
jobs.append(('us-gaap', 'NetCashProvidedByUsedInOperatingActivities', 'USD', 'CY2025'))
for tax, tag, unit, per in jobs:
    path = f'{outdir}/frames/{tag}_{per}.json'
    if os.path.exists(path) or os.path.exists(path + '.none'): continue
    for attempt in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(f'https://data.sec.gov/api/xbrl/frames/{tax}/{tag}/{unit}/{per}.json', headers=UA), timeout=60) as r:
                open(path, 'wb').write(r.read())
            break
        except urllib.error.HTTPError as e:
            if e.code == 404: open(path + '.none', 'w').write('404'); break
            time.sleep(10 * (attempt + 1))
        except Exception:
            time.sleep(10 * (attempt + 1))
    time.sleep(1.0)
print('finished')
