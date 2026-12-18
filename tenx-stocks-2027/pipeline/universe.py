# Build the US common-stock universe from the Nasdaq Trader symbol directory.
import csv, json, re, sys
raw = sys.argv[1]
out = sys.argv[2]
bad = re.compile(r'\b(warrants?|units?|rights?|preferred|depositary shares? representing|notes? due|debentures?|% |percent|trust preferred|subordinated|perpetual|contingent value|when issued|tracking stock|beneficial interest)\b', re.I)
rows = {}
def add(sym, name, exch, etf, test):
    if etf == 'Y' or test == 'Y' or not sym or '$' in sym or sym.endswith('.W') or sym.endswith('.U') or sym.endswith('.R'):
        return
    if bad.search(name) and not re.search(r'american deposit[ao]ry shares?(?! representing)', name, re.I):
        return
    ysym = sym.replace('.', '-')
    rows[ysym] = {'sym': ysym, 'name': name, 'exch': exch, 'adr': bool(re.search(r'american deposit[ao]ry|\bADS\b|\bADR\b', name, re.I))}
with open(f'{raw}/nasdaqlisted.txt', encoding='utf-8', errors='replace') as f:
    for r in csv.DictReader(f, delimiter='|'):
        if r['Symbol'].startswith('File Creation'): continue
        add(r['Symbol'], r['Security Name'], 'NASDAQ', r['ETF'], r['Test Issue'])
with open(f'{raw}/otherlisted.txt', encoding='utf-8', errors='replace') as f:
    for r in csv.DictReader(f, delimiter='|'):
        if r['ACT Symbol'].startswith('File Creation'): continue
        add(r['ACT Symbol'], r['Security Name'], {'A':'NYSE American','N':'NYSE','P':'NYSE Arca','Z':'Cboe BZX','V':'IEX'}.get(r['Exchange'], r['Exchange']), r['ETF'], r['Test Issue'])
json.dump(sorted(rows.values(), key=lambda r: r['sym']), open(out, 'w'))
print(len(rows), 'symbols;', sum(r['adr'] for r in rows.values()), 'ADR/ADS')
