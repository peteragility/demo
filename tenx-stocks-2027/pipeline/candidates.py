# 2027 candidate table: model rank/probability plus liquid funds (cash + short-term investments) and burn.
import json, sys
WORK, RAW = sys.argv[1], sys.argv[2]
AN = sys.argv[4] if len(sys.argv) > 4 else 'analysis.json'
A = json.load(open(f'{WORK}/{AN}'))
def frame(tag, per):
    try:
        return {r['cik']: r['val'] for r in json.load(open(f'{RAW}/sec/frames/{tag}_{per}.json'))['data']}
    except Exception:
        return {}
cash = frame('CashAndCashEquivalentsAtCarryingValue', 'CY2026Q3I')
cash2 = frame('CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents', 'CY2026Q3I')
ccsti = frame('CashCashEquivalentsAndShortTermInvestments', 'CY2026Q3I')
sti = [frame(t, 'CY2026Q3I') for t in ('ShortTermInvestments', 'MarketableSecuritiesCurrent', 'AvailableForSaleSecuritiesDebtSecuritiesCurrent')]
ni = frame('NetIncomeLoss', 'CY2026Q3')
ocf = frame('NetCashProvidedByUsedInOperatingActivities', 'CY2025')
panel = {(r['sym'], r['year']): r for r in json.load(open(f'{WORK}/panel.json')) if r['year'] == 2027}
out = []
for s in A['scored']:
    r = panel[(s['sym'], 2027)]; cik = r['cik']
    c = cash.get(cik) or cash2.get(cik) or 0
    extra = max([m.get(cik) or 0 for m in sti] + [0])
    liquid = max(ccsti.get(cik) or 0, c + extra)
    burn_q = max(0, -(ni.get(cik) or 0))
    ocf_q = (ocf.get(cik) or 0) / 4
    burn = max(burn_q, -ocf_q if ocf_q < 0 else 0)
    s2 = dict(s, cik=cik, liquid=liquid or None, burn_q=burn or 0, runway2=(liquid / burn) if burn and liquid else None, ocf25=ocf.get(cik), ni_q3=ni.get(cik))
    out.append(s2)
json.dump(out, open(f"{WORK}/{'candidates.json' if AN == 'analysis.json' else AN.replace('analysis', 'candidates')}", 'w'))
want = sys.argv[3].split(',') if len(sys.argv) > 3 else []
for s in out:
    if (want and s['sym'] in want) or (not want and s['rank'] <= 150):
        rw = 'profit' if (s['ni_q3'] or 0) >= 0 and (s['ocf25'] or 0) >= 0 else ('—' if s['runway2'] is None else f"{s['runway2']:.1f}q")
        print(s['rank'], s['sym'].ljust(5), f"{100*s['p5']:.1f}%", f"{s['mcap']/1e9:.2f}B", f"${s['price']:.2f}", f"liq ${(s['liquid'] or 0)/1e6:.0f}M", f"burn/q ${s['burn_q']/1e6:.0f}M", rw, f"$vol {s['dollar_vol']/1e6:.0f}M", s['sector'][:8], (s['name'] or '')[:30])
