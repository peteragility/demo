# SEC XBRL frames (all filers per period) + per-CIK submissions (tickers, SIC, former names). data.sec.gov only.
import json, os, sys, time, urllib.request, urllib.error
outdir = sys.argv[1]
os.makedirs(f'{outdir}/frames', exist_ok=True); os.makedirs(f'{outdir}/subs', exist_ok=True)
UA = {'User-Agent': 'TenxStudy/1.0', 'Accept-Encoding': 'identity'}
log = open(f'{outdir}/_log.txt', 'a')
def get(url, path, pause=0.2):
    if os.path.exists(path): return True
    for attempt in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                data = r.read()
            open(path, 'wb').write(data); time.sleep(pause); return True
        except urllib.error.HTTPError as e:
            if e.code == 404: open(path + '.none', 'w').write('404'); time.sleep(pause); return False
            log.write(f'{url} HTTP {e.code}\n'); log.flush(); time.sleep(10 * (attempt + 1))
        except Exception as e:
            log.write(f'{url} {e}\n'); log.flush(); time.sleep(10 * (attempt + 1))
    return False
jobs = []
for y in range(2014, 2027):
    for q in (1, 2, 3, 4):
        jobs.append(('dei', 'EntityCommonStockSharesOutstanding', 'shares', f'CY{y}Q{q}I'))
    for tag in ('Revenues', 'RevenueFromContractWithCustomerExcludingAssessedTax', 'SalesRevenueNet', 'RevenueFromContractWithCustomerIncludingAssessedTax'):
        for q in (2, 3):
            jobs.append(('us-gaap', tag, 'USD', f'CY{y}Q{q}'))
    for tag in ('CashAndCashEquivalentsAtCarryingValue', 'CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents'):
        jobs.append(('us-gaap', tag, 'USD', f'CY{y}Q3I'))
    jobs.append(('us-gaap', 'NetIncomeLoss', 'USD', f'CY{y}Q3'))
for tax, tag, unit, per in jobs:
    get(f'https://data.sec.gov/api/xbrl/frames/{tax}/{tag}/{unit}/{per}.json', f'{outdir}/frames/{tag}_{per}.json')
log.write('frames done\n'); log.flush()
ciks = set()
for per in ('CY2025Q2I', 'CY2025Q3I', 'CY2025Q4I', 'CY2026Q1I', 'CY2026Q2I', 'CY2026Q3I', 'CY2026Q4I'):
    p = f'{outdir}/frames/EntityCommonStockSharesOutstanding_{per}.json'
    if os.path.exists(p):
        ciks |= {r['cik'] for r in json.load(open(p))['data']}
log.write(f'{len(ciks)} recent CIKs\n'); log.flush()
for i, cik in enumerate(sorted(ciks)):
    path = f'{outdir}/subs/{cik}.json'
    if os.path.exists(path) or os.path.exists(path + '.none'): continue
    tmp = path + '.tmp'
    if get(f'https://data.sec.gov/submissions/CIK{cik:010d}.json', tmp, pause=0.15):
        d = json.load(open(tmp))
        keep = {k: d.get(k) for k in ('cik', 'name', 'tickers', 'exchanges', 'sic', 'sicDescription', 'formerNames', 'category', 'entityType', 'stateOfIncorporation', 'fiscalYearEnd')}
        rec = d.get('filings', {}).get('recent', {})
        forms = rec.get('form', []); dates = rec.get('filingDate', [])
        keep['first_10k_or_20f'] = min([dt for f, dt in zip(forms, dates) if f in ('10-K', '20-F', '40-F')], default=None)
        keep['n_recent'] = len(forms)
        json.dump(keep, open(path, 'w')); os.remove(tmp)
    if i % 500 == 0: log.write(f'subs {i}/{len(ciks)}\n'); log.flush()
log.write('finished\n'); print('finished')
