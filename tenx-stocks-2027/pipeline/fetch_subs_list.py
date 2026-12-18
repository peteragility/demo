# Fetch SEC submissions for a given CIK list (same output format as fetch_sec.py).
import json, os, sys, time, urllib.request, urllib.error
outdir, listfile, part, parts = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
UA = {'User-Agent': 'TenxStudy/1.0', 'Accept-Encoding': 'identity'}
ciks = json.load(open(listfile))[part::parts]
for cik in ciks:
    path = f'{outdir}/subs/{cik}.json'
    if os.path.exists(path) or os.path.exists(path + '.none'):
        continue
    for attempt in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(f'https://data.sec.gov/submissions/CIK{cik:010d}.json', headers=UA), timeout=60) as r:
                d = json.load(r)
            keep = {k: d.get(k) for k in ('cik', 'name', 'tickers', 'exchanges', 'sic', 'sicDescription', 'formerNames', 'category', 'entityType', 'stateOfIncorporation', 'fiscalYearEnd')}
            rec = d.get('filings', {}).get('recent', {})
            forms = rec.get('form', []); dates = rec.get('filingDate', [])
            keep['first_10k_or_20f'] = min([dt for f, dt in zip(forms, dates) if f in ('10-K', '20-F', '40-F')], default=None)
            keep['n_recent'] = len(forms)
            json.dump(keep, open(path, 'w'))
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                open(path + '.none', 'w').write('404'); break
            time.sleep(10 * (attempt + 1))
        except Exception:
            time.sleep(10 * (attempt + 1))
    time.sleep(0.2)
print('finished part', part)
