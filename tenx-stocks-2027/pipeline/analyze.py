# Case-control lift tables, walk-forward logistic model, top-N backtest and 2027 scoring.
# Pure standard library (no numpy on this machine).
import json, math, sys, statistics
from collections import defaultdict

WORK = sys.argv[1]
# Target multiple (default 5x; the published page uses 5). 'ext' adds 3-month momentum and liquidity features.
K = float(sys.argv[2]) if len(sys.argv) > 2 else 5.0
EXT = len(sys.argv) > 3 and sys.argv[3] == 'ext'
OUT = 'analysis.json' if (K == 5 and not EXT) else f"analysis_k{K:g}{'_ext' if EXT else ''}.json"
rows = json.load(open(f'{WORK}/panel.json'))
HIST = [r for r in rows if r['eligible'] and 2016 <= r['year'] <= 2026 and not r['blank_check']]
SCORE = [r for r in rows if r['eligible'] and r['year'] == 2027 and not r['blank_check']]

def hit(r, k=None):
    return 1 if (r['peak_x'] or 0) >= (K if k is None else k) else 0

def held(r, k=None):
    # still at or above the target multiple on the year's last trading day
    return 1 if (r['end_x'] or 0) >= (K if k is None else k) else 0

def bins(r):
    """One-hot feature names for a row, all as of the prior December close."""
    f = []
    m = r['mcap']
    f.append('mcap:' + ('0.5-1B' if m < 1e9 else '1-2B' if m < 2e9 else '2-5B' if m < 5e9 else '5-10B' if m < 1e10 else '10-30B' if m < 3e10 else '30B+'))
    p = r['base_actual']
    f.append('price:' + ('1-5' if p < 5 else '5-10' if p < 10 else '10-20' if p < 20 else '20-50' if p < 50 else '50+'))
    v = r['vol']
    f.append('vol:' + ('na' if v is None else '<40%' if v < .4 else '40-60%' if v < .6 else '60-80%' if v < .8 else '80-100%' if v < 1 else '100-130%' if v < 1.3 else '130%+'))
    dd = r['dd52']
    f.append('dd52:' + ('0-20%' if dd > -.2 else '20-40%' if dd > -.4 else '40-60%' if dd > -.6 else '60-75%' if dd > -.75 else '75%+'))
    a = r['r1y']
    f.append('r1y:' + ('na' if a is None else '<-60%' if a < -.6 else '-60..-20%' if a < -.2 else '-20..+20%' if a < .2 else '+20..+100%' if a < 1 else '+100%+'))
    f.append('sector:' + r['sector'])
    g, q = r['rev_growth'], r['rev_q']
    f.append('rev:' + ('none/unreported' if (q is None or q < 5e6) else 'na' if g is None else '<0%' if g < 0 else '0-25%' if g < .25 else '25-50%' if g < .5 else '50%+'))
    c = r['cash_to_mcap']
    f.append('cash/mcap:' + ('na' if c is None else '<10%' if c < .1 else '10-30%' if c < .3 else '30%+'))
    f.append('age:' + ('<1y' if r['age_days'] < 365 else '1-3y' if r['age_days'] < 1095 else '3y+'))
    pp = r.get('prior_peak_x')
    f.append('prior:' + ('5x+' if pp and pp >= 5 else '2-5x' if pp and pp >= 2 else 'other'))
    if EXT:
        m3 = r.get('r3m')
        f.append('r3m:' + ('na' if m3 is None else '<-40%' if m3 < -.4 else '-40..-10%' if m3 < -.1 else '-10..+10%' if m3 < .1 else '+10..+50%' if m3 < .5 else '+50%+'))
        dv = r.get('dollar_vol') or 0
        f.append('liq:' + ('<$5M' if dv < 5e6 else '$5-20M' if dv < 2e7 else '$20-100M' if dv < 1e8 else '$100M+'))
    return f

def lift_table(data):
    base = sum(hit(r) for r in data) / len(data)
    base10 = sum(hit(r, 10) for r in data) / len(data)
    agg = defaultdict(lambda: [0, 0, 0])
    for r in data:
        for b in bins(r):
            a = agg[b]; a[0] += 1; a[1] += hit(r); a[2] += hit(r, 10)
    out = []
    for b, (n, k5, k10) in sorted(agg.items()):
        out.append({'bin': b, 'n': n, 'k5': k5, 'k10': k10, 'rate5': k5 / n, 'lift5': (k5 / n) / base if base else None, 'rate10': k10 / n})
    return base, base10, out

def sigmoid(z):
    return 1 / (1 + math.exp(-z)) if z > -40 else 0.0

def fit(data, lam=2.0, iters=25):
    names = sorted({b for r in data for b in bins(r)})
    ix = {n: i + 1 for i, n in enumerate(names)}   # 0 = intercept
    X = [[0] + [ix[b] for b in bins(r)] for r in data]
    Y = [hit(r) for r in data]
    D = len(names) + 1
    w = [0.0] * D
    w[0] = math.log(max(sum(Y), 1) / max(len(Y) - sum(Y), 1))
    for _ in range(iters):
        g = [0.0] * D
        H = [[0.0] * D for _ in range(D)]
        for xs, y in zip(X, Y):
            p = sigmoid(sum(w[j] for j in xs))
            e = p - y; s = p * (1 - p)
            for j in xs:
                g[j] += e
                Hj = H[j]
                for k in xs:
                    Hj[k] += s
        for j in range(1, D):
            g[j] += lam * w[j]; H[j][j] += lam
        step = solve(H, g)
        w = [a - b for a, b in zip(w, step)]
        if max(abs(s_) for s_ in step) < 1e-6:
            break
    return {'w': w, 'ix': ix}

def solve(A, b):
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(M[r][c]))
        M[c], M[piv] = M[piv], M[c]
        if abs(M[c][c]) < 1e-12:
            M[c][c] = 1e-12
        for r in range(n):
            if r != c and M[r][c]:
                f = M[r][c] / M[c][c]
                Mr, Mc = M[r], M[c]
                for k in range(c, n + 1):
                    Mr[k] -= f * Mc[k]
    return [M[i][n] / M[i][i] for i in range(n)]

def predict(model, r):
    w, ix = model['w'], model['ix']
    return sigmoid(w[0] + sum(w[ix[b]] for b in bins(r) if b in ix))

def auc(pairs):
    pairs = sorted(pairs, key=lambda t: t[0])
    pos = sum(y for _, y in pairs); neg = len(pairs) - pos
    rank_sum = 0; i = 0
    while i < len(pairs):
        j = i
        while j < len(pairs) and pairs[j][0] == pairs[i][0]:
            j += 1
        avg = (i + j + 1) / 2
        rank_sum += avg * sum(y for _, y in pairs[i:j]); i = j
    return (rank_sum - pos * (pos + 1) / 2) / (pos * neg) if pos and neg else None

result = {}
base, base10, lifts = lift_table(HIST)
result['n_rows'] = len(HIST); result['n_events5'] = sum(hit(r) for r in HIST); result['n_events10'] = sum(hit(r, 10) for r in HIST)
result['base5'] = base; result['base10'] = base10; result['lifts'] = lifts
by_year = defaultdict(lambda: [0, 0, 0])
for r in HIST:
    a = by_year[r['year']]; a[0] += 1; a[1] += hit(r); a[2] += hit(r, 10)
result['by_year'] = {y: {'n': a[0], 'k5': a[1], 'k10': a[2]} for y, a in sorted(by_year.items())}

# walk-forward: train on years before T, test on T
oos = []
for T in range(2019, 2027):
    train = [r for r in HIST if r['year'] < T]
    test = [r for r in HIST if r['year'] == T]
    m = fit(train)
    for r in test:
        oos.append((predict(m, r), r))
    print('fold', T, len(train), len(test), file=sys.stderr)
pairs = [(p, hit(r)) for p, r in oos]
result['oos_auc5'] = auc(pairs)
result['oos_auc10'] = auc([(p, hit(r, 10)) for p, r in oos])
oos_sorted = sorted(oos, key=lambda t: -t[0])
def top_share(frac):
    by = defaultdict(list)
    for p, r in oos:
        by[r['year']].append((p, r))
    n = k5 = k10 = hd = x5 = 0; ends = []
    for y, lst in by.items():
        lst.sort(key=lambda t: -t[0]); cut = max(1, round(len(lst) * frac))
        for p, r in lst[:cut]:
            n += 1; k5 += hit(r); k10 += hit(r, 10); hd += held(r); x5 += hit(r, 5); ends.append(r['end_x'])
    return {'frac': frac, 'n': n, 'k5': k5, 'k10': k10, 'rate5': k5 / n, 'rate10': k10 / n,
            'hold': hd, 'rate_hold': hd / n, 'x5': x5, 'rate_x5': x5 / n,
            'mean_end_x': statistics.mean(ends), 'median_end_x': statistics.median(ends)}
result['oos_base5'] = sum(y for _, y in pairs) / len(pairs)
result['oos_top'] = [top_share(f) for f in (0.01, 0.02, 0.05, 0.10)]
# size gradient including $100-500M companies (more survivorship bias there: shown for context only)
small = [r for r in rows if 2016 <= r['year'] <= 2026 and r['mcap'] and r['base_actual'] >= 1 and not r['blank_check'] and not r['adr']]
grad = defaultdict(lambda: [0, 0, 0])
for r in small:
    m = r['mcap']
    b = '0.1-0.3B' if m < 3e8 else '0.3-0.5B' if m < 5e8 else '0.5-1B' if m < 1e9 else '1-2B' if m < 2e9 else '2-5B' if m < 5e9 else '5-10B' if m < 1e10 else '10B+'
    if m < 1e8: continue
    g = grad[b]; g[0] += 1; g[1] += hit(r); g[2] += hit(r, 10)
result['size_gradient'] = {b: {'n': g[0], 'k5': g[1], 'k10': g[2], 'rate5': g[1] / g[0]} for b, g in grad.items()}

# calibration by predicted-probability decile (out of sample)
dec = []
for i in range(10):
    seg = oos_sorted[i * len(oos_sorted) // 10:(i + 1) * len(oos_sorted) // 10]
    dec.append({'decile': i + 1, 'pred': statistics.mean(p for p, _ in seg), 'actual': statistics.mean(hit(r) for _, r in seg), 'n': len(seg)})
result['oos_deciles'] = dec
# top-20 equal-weight portfolio each test year (held Dec->Dec), vs the eligible universe
port = []
for T in range(2019, 2027):
    lst = sorted([(p, r) for p, r in oos if r['year'] == T], key=lambda t: -t[0])
    top = [r for _, r in lst[:20]]
    allr = [r for _, r in lst]
    port.append({'year': T, 'top20_mean_end_x': statistics.mean(r['end_x'] for r in top),
                 'top20_median_end_x': statistics.median(r['end_x'] for r in top),
                 'top20_hits5': sum(hit(r) for r in top), 'top20_hits10': sum(hit(r, 10) for r in top), 'top20_hold': sum(held(r) for r in top),
                 'univ_mean_end_x': statistics.mean(r['end_x'] for r in allr), 'univ_median_end_x': statistics.median(r['end_x'] for r in allr),
                 'top20': [[r['sym'], round(r['peak_x'], 2), round(r['end_x'], 2), r['mcap']] for r in top]})
result['portfolio'] = port

# final model on all history, score 2027
final = fit(HIST)
result['weights'] = sorted(((n, final['w'][i]) for n, i in final['ix'].items()), key=lambda t: -t[1])
result['intercept'] = final['w'][0]
scored = sorted(((predict(final, r), r) for r in SCORE), key=lambda t: -t[0])
# Platt calibration on the out-of-sample predictions: calibrated = sigmoid(a + b * logit(raw))
def logit(q):
    q = min(max(q, 1e-6), 1 - 1e-6); return math.log(q / (1 - q))
def platt(outcome):
    a_, b_ = 0.0, 1.0
    for _ in range(50):
        ga = gb = haa = hab = hbb = 0.0
        for q, r in oos:
            z = logit(q); pr = sigmoid(a_ + b_ * z); e_ = pr - outcome(r); w_ = pr * (1 - pr)
            ga += e_; gb += e_ * z; haa += w_; hab += w_ * z; hbb += w_ * z * z
        haa += 1e-9; hbb += 1e-9
        det = haa * hbb - hab * hab
        if det <= 0: break
        da = (hbb * ga - hab * gb) / det; db = (haa * gb - hab * ga) / det
        m_ = max(abs(da), abs(db))
        if m_ > 1: da /= m_; db /= m_
        a_ -= da; b_ -= db
        if abs(da) + abs(db) < 1e-9: break
    return a_, b_
a_, b_ = platt(hit)
result['platt'] = [a_, b_]
cal = lambda q: sigmoid(a_ + b_ * logit(q))
ah, bh = platt(held)
cal_hold = lambda q: sigmoid(ah + bh * logit(q))
a5, b5 = platt(lambda r: hit(r, 5))
cal_x5 = lambda q: sigmoid(a5 + b5 * logit(q))
result['platt_hold'] = [ah, bh]; result['platt_x5'] = [a5, b5]
result['oos_auc_hold'] = auc([(p, held(r)) for p, r in oos])
result['oos_auc_x5'] = auc([(p, hit(r, 5)) for p, r in oos])
result['K'] = K; result['ext'] = EXT
result['n_hold'] = sum(held(r) for r in HIST); result['n_x5'] = sum(hit(r, 5) for r in HIST)
ev5 = [r for r in HIST if hit(r)]
result['ratio10'] = sum(hit(r, 10) for r in ev5) / len(ev5)
oos_cal = [(cal(q), hit(r)) for q, r in oos]
result['oos_cal_deciles'] = []
srt = sorted(oos_cal, key=lambda t: -t[0])
for i in range(10):
    seg = srt[i * len(srt) // 10:(i + 1) * len(srt) // 10]
    result['oos_cal_deciles'].append([statistics.mean(c for c, _ in seg), statistics.mean(y for _, y in seg)])
seg = srt[:len(srt) // 50]
result['oos_cal_top2'] = [statistics.mean(c for c, _ in seg), statistics.mean(y for _, y in seg), len(seg)]
# probability of 10x given the 5x model: use the historical share of 5x events that reached 10x in the same predicted band
top_hist = [r for p, r in oos_sorted[:max(1, len(oos_sorted) // 50)]]
ratio10 = (sum(hit(r, 10) for r in top_hist) / max(1, sum(hit(r) for r in top_hist)))
result['ratio10_top2pct'] = ratio10
result['scored_n'] = len(scored)
# Rank-band calibration: each year's out-of-sample predictions ranked within that year; the hit rate of each
# percentile band is what a stock in that band of the 2027 ranking is assigned. Monotone by pooling (PAV).
BANDS = [0.005, 0.01, 0.02, 0.03, 0.05, 0.10, 0.20, 0.50, 1.0]
def band_of(pct):
    for i, hi in enumerate(BANDS):
        if pct <= hi:
            return i
    return len(BANDS) - 1
by_year = defaultdict(list)
for q, r in oos:
    by_year[r['year']].append((q, r))
cnt = [[0, 0, 0, 0] for _ in BANDS]   # n, touch K, hold K, touch 5x
for y, lst in by_year.items():
    lst.sort(key=lambda t: -t[0])
    for i, (q, r) in enumerate(lst):
        b = band_of((i + 1) / len(lst)); c = cnt[b]
        c[0] += 1; c[1] += hit(r); c[2] += held(r); c[3] += hit(r, 5)
def pav(vals, wts):
    # non-increasing isotonic fit over bands ordered from top to bottom
    blocks = [[v, w, 1] for v, w in zip(vals, wts)]
    i = 0
    while i < len(blocks) - 1:
        if blocks[i][0] < blocks[i + 1][0]:
            v1, w1, n1 = blocks[i]; v2, w2, n2 = blocks[i + 1]
            blocks[i] = [(v1 * w1 + v2 * w2) / (w1 + w2), w1 + w2, n1 + n2]; del blocks[i + 1]
            i = max(i - 1, 0)
        else:
            i += 1
    out = []
    for v, w, n in blocks:
        out += [v] * n
    return out
ns = [c[0] for c in cnt]
band_touch = pav([c[1] / c[0] for c in cnt], ns)
band_hold = pav([c[2] / c[0] for c in cnt], ns)
band_x5 = pav([c[3] / c[0] for c in cnt], ns)
result['bands'] = [{'upto': hi, 'n': c[0], 'touch': c[1], 'hold': c[2], 'x5': c[3], 'p_touch': bt, 'p_hold': bh, 'p_x5': b5}
                   for hi, c, bt, bh, b5 in zip(BANDS, cnt, band_touch, band_hold, band_x5)]
result['scored'] = [{'sym': r['sym'], 'name': r['name'], 'rank': i + 1, 'raw': p, 'p5': cal(p), 'p10': cal(p) * result['ratio10'], 'p_hold': cal_hold(p), 'p_x5': cal_x5(p), 'pct': (i + 1) / len(scored), 'b_touch': band_touch[band_of((i + 1) / len(scored))], 'b_hold': band_hold[band_of((i + 1) / len(scored))], 'b_x5': band_x5[band_of((i + 1) / len(scored))], 'dollar_vol': r['dollar_vol'], 'age_days': r['age_days'], 'ni_q': r['ni_q'], 'r3m': r['r3m'], 'sector': r['sector'], 'mcap': r['mcap'], 'price': r['base_actual'],
                     'vol': r['vol'], 'dd52': r['dd52'], 'r1y': r['r1y'], 'rev_growth': r['rev_growth'], 'rev_q': r['rev_q'],
                     'cash': r['cash'], 'cash_to_mcap': r['cash_to_mcap'], 'runway_q': r['runway_q'], 'prior_peak_x': r.get('prior_peak_x'),
                     'adr': r['adr'], 'bins': bins(r)} for i, (p, r) in enumerate(scored)]
json.dump(result, open(f'{WORK}/{OUT}', 'w'), indent=1, default=str)
print('target', K, 'ext', EXT, '->', OUT, '| held events', result['n_hold'], '| AUC hold', result['oos_auc_hold'], '| AUC 5x', result['oos_auc_x5'])
print('rows', len(HIST), 'events5', result['n_events5'], 'events10', result['n_events10'], 'base5 %.3f%%' % (100 * base))
print('OOS AUC5', result['oos_auc5'], 'AUC10', result['oos_auc10'])
for t in result['oos_top']:
    print('top %.0f%%: n=%d hit=%d (%.2f%%) held=%d (%.2f%%) 5x=%d 10x=%d mean end %.2fx median %.2fx' % (100 * t['frac'], t['n'], t['k5'], 100 * t['rate5'], t['hold'], 100 * t['rate_hold'], t['x5'], t['k10'], t['mean_end_x'], t['median_end_x']))
for p_ in port:
    print(p_['year'], 'top20 mean %.2f median %.2f hits5 %d | universe mean %.2f median %.2f' % (p_['top20_mean_end_x'], p_['top20_median_end_x'], p_['top20_hits5'], p_['univ_mean_end_x'], p_['univ_median_end_x']))
print('scored 2027:', len(scored), 'platt', result['platt'], 'ratio10', result['ratio10'], 'cal top2%', result['oos_cal_top2'])
for b in result['bands']: print('band <=%.1f%%: n=%d touch=%d hold=%d 5x=%d -> P(touch) %.1f%% P(hold) %.1f%% P(5x) %.1f%%' % (100*b['upto'], b['n'], b['touch'], b['hold'], b['x5'], 100*b['p_touch'], 100*b['p_hold'], 100*b['p_x5']))
print([(s['sym'], round(100*s['b_touch'],1)) for s in result['scored'][:40]])
