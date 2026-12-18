# Build a point-in-time stock-year panel: one row per (symbol, year) with features as of the prior
# December close and the outcome within the year. Inputs are the raw downloads; nothing is fetched here.
import bisect, json, math, os, sys, glob, datetime as dt
from collections import defaultdict

RAW, WORK = sys.argv[1], sys.argv[2]
YEARS = list(range(2015, 2028))  # 2015 only feeds "prior-year 5x" for 2016; 2027 = scoring year
MIN_MCAP, MIN_PRICE = 5e8, 1.0

def d(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).date()

# ---------- SEC: ticker -> company ----------
subs = {}
for p in glob.glob(f'{RAW}/sec/subs/*.json'):
    try:
        s = json.load(open(p))
    except Exception:
        continue
    s['cik'] = int(s['cik'])
    subs[s['cik']] = s
tick2cik = {}
for cik, s in subs.items():
    for t in s.get('tickers') or []:
        t = t.upper().replace('.', '-')
        prev = tick2cik.get(t)
        if prev is None or (s.get('n_recent') or 0) > (subs[prev].get('n_recent') or 0):
            tick2cik[t] = cik

def frame_rows(tag, per):
    p = f'{RAW}/sec/frames/{tag}_{per}.json'
    if not os.path.exists(p):
        return []
    try:
        return json.load(open(p))['data']
    except Exception:
        return []

dei = defaultdict(list)   # cik -> [(date, shares)]
wavg = defaultdict(list)  # cik -> [(end date, shares)]
for y in range(2014, 2027):
    for q in (1, 2, 3, 4):
        for r in frame_rows('EntityCommonStockSharesOutstanding', f'CY{y}Q{q}I'):
            dei[r['cik']].append((dt.date.fromisoformat(r['end']), r['val']))
    for per in (f'CY{y}Q1', f'CY{y}Q2', f'CY{y}Q3', f'CY{y}'):
        for r in frame_rows('WeightedAverageNumberOfSharesOutstandingBasic', per):
            wavg[r['cik']].append((dt.date.fromisoformat(r['end']), r['val']))
for m in (dei, wavg):
    for k in m:
        m[k].sort()

REV_TAGS = ('RevenueFromContractWithCustomerExcludingAssessedTax', 'Revenues', 'SalesRevenueNet', 'RevenueFromContractWithCustomerIncludingAssessedTax')
rev = defaultdict(dict)   # cik -> {(y, q): value}
for y in range(2014, 2027):
    for q in (2, 3):
        for tag in REV_TAGS:
            for r in frame_rows(tag, f'CY{y}Q{q}'):
                rev[r['cik']].setdefault((y, q), r['val'])
cash = defaultdict(dict)  # cik -> {y: Q3 cash}
for y in range(2014, 2027):
    for tag in ('CashAndCashEquivalentsAtCarryingValue', 'CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents'):
        for r in frame_rows(tag, f'CY{y}Q3I'):
            cash[r['cik']].setdefault(y, r['val'])
ni = defaultdict(dict)    # cik -> {y: Q3 net income}
for y in range(2014, 2027):
    for r in frame_rows('NetIncomeLoss', f'CY{y}Q3'):
        ni[r['cik']][y] = r['val']

def latest(series, when, window=270):
    best = None
    for day, v in series:
        if day <= when and (when - day).days <= window:
            best = (day, v)
        elif day > when:
            break
    return best

def renamed_soon(cik, when, months=24):
    for fn in (subs.get(cik, {}).get('formerNames') or []):
        try:
            b = dt.date.fromisoformat(fn['to'][:10])
        except Exception:
            continue
        if when < b <= when + dt.timedelta(days=30 * months):
            return True
    return False

def shares_at(cik, when, splits):
    # Cover-page counts (dei) are as reported. Weighted-average counts are often restated in later filings
    # (splits, reverse-merger comparatives), so they are used only when no split or rename follows soon after.
    a = latest(dei.get(cik, []), when)
    b = latest(wavg.get(cik, []), when)
    a = a if a and a[1] and a[1] > 0 else None
    b = b if b and b[1] and b[1] > 0 else None
    soon = [r for day, r in splits if when < day <= when + dt.timedelta(days=913)]
    partial, f = [], 1.0
    for r in soon:
        f *= r; partial.append(f)
    wavg_safe = not soon and not renamed_soon(cik, when)
    if a and b and b[1] > 1.3 * a[1]:
        ratio = b[1] / a[1]
        if any(abs(ratio - q) / q < 0.15 for q in partial):
            return a[1], 'dei', a[0]        # the gap is just a later split restatement
        if wavg_safe:
            return b[1], 'wavg', b[0]       # cover page lists one share class only
        return None, 'ambiguous', None
    if a:
        return a[1], 'dei', a[0]
    if b and wavg_safe:
        return b[1], 'wavg', b[0]
    return None, None, None

def latest_shares(cik, splits=()):
    xs = [x for x in (dei.get(cik) or []) + (wavg.get(cik) or []) if x[1] and x[1] > 0]
    if not xs:
        return None
    day, val = max(xs)
    for sday, ratio in splits:
        if sday > day:
            val *= ratio
    return val

def sector(sic):
    try:
        s = int(sic)
    except Exception:
        return 'other'
    if s in (2833, 2834, 2835, 2836, 8731):
        return 'bio'
    if 3841 <= s <= 3851 or s in (8071, 8090, 8093, 8062, 8060, 8011, 8000):
        return 'medtech_health'
    if 3570 <= s <= 3579 or 3600 <= s <= 3699 or s in (3812, 3820, 3821, 3823, 3825, 3826, 3827, 3829):
        return 'hardware_semis'
    if 7370 <= s <= 7379 or s in (4813, 4899, 7389):
        return 'software_internet'
    if 1000 <= s <= 1099 or s in (1400, 1220, 1221, 3330, 3334, 3339, 3310, 3312):
        return 'metals_mining'
    if s in (1311, 1381, 1382, 1389, 2911, 4922, 4923, 4924, 4932, 1200) or 4900 <= s <= 4991:
        return 'energy_utilities'
    if 6000 <= s <= 6799:
        return 'financial'
    if 3711 <= s <= 3799:
        return 'autos_aero'
    return 'other'

def name_then(cik, when, current):
    for fn in (subs.get(cik, {}).get('formerNames') or []):
        try:
            a = dt.date.fromisoformat(fn['from'][:10]); b = dt.date.fromisoformat(fn['to'][:10])
        except Exception:
            continue
        if a <= when <= b:
            return fn['name']
    return current

uni = {r['sym']: r for r in json.load(open(f'{WORK}/universe.json'))}
rows, stats = [], defaultdict(int)
for p in sorted(glob.glob(f'{RAW}/yh/*.json')):
    if os.path.basename(p).startswith('_'):
        continue
    try:
        x = json.load(open(p))
    except Exception:
        stats['bad_json'] += 1
        continue
    sym = x['sym']
    if x.get('it') != 'EQUITY' or x.get('cur') != 'USD':
        stats['not_usd_equity'] += 1
        continue
    T, C, A, V = x['t'], x['c'], x['a'], x['v']
    pts = [(d(t), c, a, v or 0) for t, c, a, v in zip(T, C, A, V) if c and a and c > 0 and a > 0]
    if len(pts) < 30:
        stats['short_history'] += 1
        continue
    days = [p_[0] for p_ in pts]
    splits = sorted((d(s[0]), (s[1] or 1) / (s[2] or 1)) for s in x.get('sp') or [] if s[1] and s[2])
    def factor_after(when):
        f = 1.0
        for day, ratio in splits:
            if day > when:
                f *= ratio
        return f
    cik = tick2cik.get(sym.upper())
    sub = subs.get(cik, {})
    now_shares = latest_shares(cik, splits) if cik else None
    sec = sector(sub.get('sic'))
    first_day = days[0]
    meta = uni.get(sym, {})
    # index helpers
    start_rows = len(rows)
    def idx_on_or_before(when):
        i = bisect.bisect_right(days, when) - 1
        return i if i >= 0 else None
    peak_by_year = {}
    for y in YEARS:
        if y == 2027:
            b = len(pts) - 1
            if days[b] < dt.date(2026, 12, 10):
                continue
        else:
            b = idx_on_or_before(dt.date(y - 1, 12, 31))
            if b is None or days[b] < dt.date(y - 1, 12, 15):
                continue
        bday, bclose, badj, _ = pts[b]
        actual = bclose * factor_after(bday)
        sh, shsrc, shday = shares_at(cik, bday, splits) if cik else (None, None, None)
        if sh and shday:
            for day, ratio in splits:            # splits between the share report and the base day
                if shday < day <= bday:
                    sh *= ratio
        if sh and now_shares:
            cur_basis = sh * factor_after(bday)     # shares at the base date, in today's split basis
            if cur_basis > 1.6 * now_shares or cur_basis < now_shares / 150:
                sh, shsrc = None, 'inconsistent'
        mcap = actual * sh if sh else None
        # outcome window: trading days in year y
        if y < 2027:
            e = idx_on_or_before(dt.date(y, 12, 31))
            win = pts[b + 1:e + 1]
        else:
            win = []
        peak_x = end_x = low_x = None
        peak_day = None
        bad = 0
        if win:
            # drop bad prints: a >2.5x one-day jump that falls back below 1.3x the prior close within 15 days
            keep = [True] * len(win)
            for i in range(len(win)):
                prev = win[i - 1][2] if i else badj
                if win[i][2] / prev > 2.5:
                    nxt = [j for j in range(i + 1, min(len(win), i + 16)) if win[j][2] < 1.3 * prev]
                    if nxt:
                        for j in range(i, nxt[0]):
                            keep[j] = False
            bad = keep.count(False)
            win = [w for w, k_ in zip(win, keep) if k_] or win
            pk = max(range(len(win)), key=lambda i: win[i][2])
            peak_x = win[pk][2] / badj
            peak_day = win[pk][0]
            end_x = win[-1][2] / badj
            low_x = min(w[2] for w in win) / badj
            gaps = max(((win[i][0] - (win[i - 1][0] if i else bday)).days for i in range(len(win))), default=0)
            jumps = max((win[i][2] / (win[i - 1][2] if i else badj) for i in range(len(win))), default=1)
        else:
            gaps = jumps = None
        peak_by_year[y] = peak_x
        # features from history up to the base day
        h = pts[max(0, b - 252):b + 1]
        rets = [math.log(h[i][2] / h[i - 1][2]) for i in range(1, len(h))]
        vol = (math.sqrt(sum((r - sum(rets) / len(rets)) ** 2 for r in rets) / (len(rets) - 1)) * math.sqrt(252)) if len(rets) >= 60 else None
        hi = max(q[2] for q in h)
        r1y = (badj / pts[b - 252][2] - 1) if b >= 252 else None
        r3m = (badj / pts[b - 63][2] - 1) if b >= 63 else None
        dvol = sum(q[1] * q[3] for q in pts[max(0, b - 62):b + 1]) / len(pts[max(0, b - 62):b + 1])
        yr = bday.year
        q_now = (yr, 3) if (cik in rev and (yr, 3) in rev[cik]) else (yr, 2)
        rv_now = rev.get(cik, {}).get(q_now)
        rv_prev = rev.get(cik, {}).get((q_now[0] - 1, q_now[1]))
        rgrowth = (rv_now / rv_prev - 1) if (rv_now is not None and rv_prev and rv_prev > 0) else None
        ch = cash.get(cik, {}).get(yr)
        nq = ni.get(cik, {}).get(yr)
        rows.append({
            'sym': sym, 'year': y, 'cik': cik, 'name': sub.get('name') or meta.get('name'),
            'name_then': name_then(cik, bday, sub.get('name') or meta.get('name')) if cik else meta.get('name'),
            'adr': meta.get('adr', False), 'sic': sub.get('sic'), 'sector': sec, 'blank_check': str(sub.get('sic')) == '6770',
            'base_day': bday.isoformat(), 'base_adj': badj, 'base_actual': actual, 'shares': sh, 'shares_src': shsrc,
            'mcap': None if meta.get('adr') else mcap, 'eligible': bool(mcap and mcap >= MIN_MCAP and actual >= MIN_PRICE and not meta.get('adr')),
            'vol': vol, 'dd52': badj / hi - 1, 'r1y': r1y, 'r3m': r3m, 'age_days': (bday - first_day).days,
            'dollar_vol': dvol, 'rev_q': rv_now, 'rev_growth': rgrowth, 'cash': ch, 'cash_to_mcap': (ch / mcap) if (ch and mcap) else None,
            'ni_q': nq, 'runway_q': (ch / -nq) if (ch and nq and nq < 0) else None,
            'peak_x': peak_x, 'end_x': end_x, 'low_x': low_x, 'peak_day': peak_day.isoformat() if peak_day else None,
            'max_gap_days': gaps, 'max_day_jump': jumps, 'bad_days': bad, 'revsplit_factor': factor_after(bday),
        })
    # post-peak drawdown: lowest close within 24 months after the peak, and whether 24 months have passed
    for r in rows[start_rows:]:
        if not r['peak_day']:
            r['dd24'] = r['dd24_full'] = None
            continue
        pd_ = dt.date.fromisoformat(r['peak_day'])
        i0 = bisect.bisect_left(days, pd_); i1 = bisect.bisect_right(days, pd_ + dt.timedelta(days=730))
        seg = pts[i0:i1]
        r['dd24'] = min(q[2] for q in seg) / pts[i0][2] - 1 if seg else None
        r['dd24_full'] = days[-1] >= pd_ + dt.timedelta(days=730)
        r['x_now'] = pts[-1][2] / r['base_adj']
    stats['symbols'] += 1

# second pass: prior-year flags and 24-month post-peak drawdowns for events
by_sym = defaultdict(dict)
for r in rows:
    by_sym[r['sym']][r['year']] = r
for sym, yrs in by_sym.items():
    for y, r in yrs.items():
        prev = yrs.get(y - 1)
        r['prior_peak_x'] = prev['peak_x'] if prev else None
json.dump(rows, open(f'{WORK}/panel.json', 'w'))
elig = defaultdict(int); ev = defaultdict(int)
for r in rows:
    if r['eligible'] and 2016 <= r['year'] <= 2026:
        elig[r['year']] += 1
        if r['peak_x'] and r['peak_x'] >= 5:
            ev[r['year']] += 1
print(dict(stats))
print('eligible by year', dict(sorted(elig.items())))
print('5x events by year', dict(sorted(ev.items())))
print('2027 eligible', sum(1 for r in rows if r['year'] == 2027 and r['eligible']))
