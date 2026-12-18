# Daily split-adjusted closes, adjusted closes, volume and split events from Yahoo's chart endpoint.
# Resumable: skips symbols already saved. Polite: ~3 requests/s, backs off on 429/5xx.
import json, os, sys, time, urllib.request, urllib.error
uni, outdir = sys.argv[1], sys.argv[2]
os.makedirs(outdir, exist_ok=True)
syms = [r['sym'] for r in json.load(open(uni))]
P1, P2 = 1401580800, int(time.time())  # 2014-06-01 .. now
UA = {'User-Agent': 'Mozilla/5.0'}
done = fail = 0
log = open(os.path.join(outdir, '_log.txt'), 'a')
for i, s in enumerate(syms):
    path = os.path.join(outdir, s + '.json')
    if os.path.exists(path) or os.path.exists(path + '.none'):
        continue
    url = f'https://query1.finance.yahoo.com/v8/finance/chart/{s}?period1={P1}&period2={P2}&interval=1d&events=split&includeAdjustedClose=true'
    for attempt in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                d = json.load(r)
            res = (d.get('chart') or {}).get('result') or []
            if not res or not res[0].get('timestamp'):
                open(path + '.none', 'w').write('empty'); fail += 1; break
            x = res[0]; m = x['meta']; q = x['indicators']['quote'][0]
            adj = (x['indicators'].get('adjclose') or [{}])[0].get('adjclose') or q['close']
            sp = [[int(k), v.get('numerator'), v.get('denominator')] for k, v in ((x.get('events') or {}).get('splits') or {}).items()]
            json.dump({'sym': s, 'ft': m.get('firstTradeDate'), 'it': m.get('instrumentType'), 'cur': m.get('currency'),
                       'px': m.get('regularMarketPrice'), 'pxt': m.get('regularMarketTime'), 'ex': m.get('fullExchangeName'),
                       't': x['timestamp'], 'c': q['close'], 'a': adj, 'v': q['volume'], 'sp': sp}, open(path, 'w'), separators=(',', ':'))
            done += 1; break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                open(path + '.none', 'w').write('404'); fail += 1; break
            wait = 60 * (attempt + 1) if e.code == 429 else 5 * (attempt + 1)
            log.write(f'{s} HTTP {e.code}, wait {wait}s\n'); log.flush(); time.sleep(wait)
        except Exception as e:
            log.write(f'{s} {type(e).__name__} {e}\n'); log.flush(); time.sleep(5 * (attempt + 1))
    time.sleep(0.33)
    if i % 250 == 0:
        log.write(f'progress {i}/{len(syms)} saved={done} empty={fail}\n'); log.flush()
log.write(f'finished saved={done} empty={fail}\n')
print('finished', done, fail)
