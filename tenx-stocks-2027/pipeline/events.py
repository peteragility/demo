# Historical 5x events from the panel, joined to hand-checked drivers; flags data artefacts for review.
import json, sys
WORK, CUR = sys.argv[1], sys.argv[2]
rows = json.load(open(f'{WORK}/panel.json'))
drivers = json.load(open(f'{CUR}/drivers.json'))
out, missing, excluded = [], [], []
for r in rows:
    if not (r['eligible'] and 2016 <= r['year'] <= 2026 and (r['peak_x'] or 0) >= 5 and not r['blank_check']):
        continue
    key = f"{r['sym']}:{r['year']}"
    flags = []
    if (r['max_gap_days'] or 0) > 20: flags.append(f"gap {r['max_gap_days']}d")
    if (r['max_day_jump'] or 1) > 4: flags.append(f"1-day x{r['max_day_jump']:.1f}")
    if r['revsplit_factor'] < 0.02: flags.append(f"reverse splits x{1 / r['revsplit_factor']:.0f}")
    if (r['max_day_jump'] or 1) > 20:
        excluded.append((key, f"一日 {r['max_day_jump']:.0f} 倍：破產重組／轉板造成嘅價格斷層，唔係真實回報")); continue
    d = drivers.get(key)
    if d and d.get('exclude'):
        excluded.append((key, d['exclude'])); continue
    if not d:
        missing.append((key, r['name'], r['name_then'], r['sector'], round(r['mcap'] / 1e9, 2), round(r['base_actual'], 2), round(r['peak_x'], 1), round(r['end_x'], 1), r['peak_day'], flags))
        d = {'cat': 'other', 'driver': '（驅動待核實）'}
    out.append({'year': r['year'], 'sym': r['sym'], 'name': r['name'], 'name_then': r['name_then'], 'cat': d['cat'], 'driver': d['driver'],
                'mcap': r['mcap'], 'peak_x': r['peak_x'], 'end_x': r['end_x'], 'dd24': r['dd24'], 'dd24_full': r['dd24_full'], 'flags': flags,
                'sector': r['sector'], 'peak_day': r['peak_day']})
json.dump(out, open(f'{WORK}/events.json', 'w'), indent=0, ensure_ascii=False)
json.dump(excluded, open(f'{WORK}/events_excluded.json', 'w'), ensure_ascii=False, indent=0)
for x in excluded: print('EXCLUDED', *x)
print(len(out), 'events;', len(excluded), 'excluded;', len(missing), 'need drivers')
for m in missing:
    print(*m, sep=' | ')
