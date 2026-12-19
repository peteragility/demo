# Render tenx-stocks-2027/index.html from the analysis output and the hand-checked files in curated/.
import html, json, math, os, re, statistics, sys
from collections import Counter, defaultdict

WORK, CUR, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
A = json.load(open(f'{WORK}/analysis.json'))
EV = json.load(open(f'{WORK}/events.json'))           # curated historical events (built by events.py)
PICKS = json.load(open(f'{CUR}/picks.json'))
V1 = json.load(open(f'{CUR}/v1.json'))
NOTES = json.load(open(f'{CUR}/notes.json'))
CSS = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'base.css')).read()
CAND = {c['sym']: c for c in json.load(open(f'{WORK}/candidates.json'))}
N2027 = len(CAND)
# 3x lens: same stock-years, target = touched 3x within the year; ext = robustness model with momentum + liquidity
A3 = json.load(open(f'{WORK}/analysis_k3.json'))
CAND3 = {c['sym']: c for c in json.load(open(f'{WORK}/candidates_k3.json'))}
EXT3 = {s_['sym']: s_['rank'] for s_ in json.load(open(f'{WORK}/analysis_k3_ext.json'))['scored']}
P3 = json.load(open(f'{CUR}/picks3.json'))
N3 = len(CAND3)
CUT = round(N2027 * 0.05)
CUT3 = round(N3 * 0.05)
def funded(c):
    prof = (c['ni_q3'] or 0) >= 0 and (c['ocf25'] or 0) >= 0
    return prof, prof or (c['runway2'] or 0) >= 4
def fund_text(c):
    prof, _ = funded(c)
    return '有盈利／正現金流' if prof else ('資金 5 年以上' if (c['runway2'] or 0) >= 20 else f"資金約 {c['runway2']:.0f} 季" if c['runway2'] else '資金已核實')
for p_ in PICKS:
    c = CAND[p_['sym']]
    p_.update(rank=c['rank'], p5=c['p5'], p10=c['p10'], mcap=c['mcap'], price=c['price'], vol=c['vol'], dd52=c['dd52'])
    prof = (c['ni_q3'] or 0) >= 0 and (c['ocf25'] or 0) >= 0
    fund_ok = prof or (c['runway2'] or 0) >= 4
    fund_txt = '有盈利／正現金流' if prof else ('資金 5 年以上' if (c['runway2'] or 0) >= 20 else f"資金約 {c['runway2']:.0f} 季" if c['runway2'] else '資金已核實')
    p_['gates'] = [(f"模型 #{c['rank']}／{N2027:,}（前 5%）", c['rank'] <= round(N2027 * 0.05)),
                   (f"日均成交 US${c['dollar_vol'] / 1e6:.0f}M", c['dollar_vol'] >= 5e6), (fund_txt, fund_ok), (p_['catalyst_ok'], True)]
for v in V1:
    v['p5'] = CAND[v['sym']]['p5'] if v['sym'] in CAND else None
e = html.escape

def pct(x, d=1):
    return f'{100 * x:.{d}f}%'

def money(v):
    return f'US${v / 1e9:.1f}B' if v >= 1e9 else f'US${v / 1e6:.0f}M'

CAT = {'bio': ('Biotech 二元事件', '#c0392b'), 'theme': ('主題動量', '#1f6feb'), 'meme': ('Meme／熱炒', '#8e44ad'),
       'fund': ('基本因素拐點', '#1a7f5c'), 'commodity': ('商品週期', '#b9770e'), 'other': ('其他／特殊事件', '#667685')}

n_rows, k5, k10 = A['n_rows'], A['n_events5'], A['n_events10']
base5, base10 = A['base5'], A['base10']
top1 = next(t for t in A['oos_top'] if t['frac'] == 0.02)
top5 = next(t for t in A['oos_top'] if t['frac'] == 0.05)
held = sum(1 for x in EV if x['end_x'] >= 5)
dd_full = [x['dd24'] for x in EV if x['dd24_full'] and x['dd24'] is not None]
dd_med = statistics.median(dd_full) if dd_full else None
dd_half = sum(1 for v in dd_full if v <= -0.5)
port = A['portfolio']
port_med = statistics.median(p['top20_median_end_x'] for p in port)
port_mean = statistics.mean(p['top20_mean_end_x'] for p in port)
univ_mean = statistics.mean(p['univ_mean_end_x'] for p in port)
import math
port_cum = math.prod(p['top20_mean_end_x'] for p in port)
univ_cum = math.prod(p['univ_mean_end_x'] for p in port)
years_with = sorted({x['year'] for x in EV})
zero_years = [y for y in range(2016, 2027) if y not in years_with]

# ---------- sections ----------
def kpis():
    cards = [
        ('一年內曾升 ≥5 倍', f'{len(EV)}', f'2016–2026 年初市值 ≥US$5 億嘅美股；其中 {sum(1 for x in EV if x["peak_x"] >= 10)} 個 ≥10x；年底仍守住 5x：{held}'),
        ('基礎機率（每隻每年）', pct(base5, 2), f'約 {n_rows // 11:,} 隻合資格股／年；10x 為 {pct(base10, 2)}'),
        ('模型最高 2%（樣本外）', pct(top1['rate5'], 1), f'5x 命中率，係同期基礎（{pct(A["oos_base5"], 2)}）嘅 {top1["rate5"] / A["oos_base5"]:.1f} 倍；每年只用之前嘅數據揀'),
        ('見頂後 24 個月中位回落', f'−{abs(dd_med) * 100:.0f}%' if dd_med is not None else '—', f'{dd_half}／{len(dd_full)} 個案例跌超過一半'),
        ('放寬到 3x：每年買 Top 20', f'{X3["port_cum"]:.2f}x', f'2019–2026 樣本外複合；全市場 {X3["univ_cum"]:.2f}x，8 年贏 {X3["beat"]} 年'),
        ('每年買 5x 模型 Top 20（樣本外）', f'{port_cum:.2f}x', f'2019–2026 複合；全市場等權 {univ_cum:.2f}x。即係跑輸'),
    ]
    return '<section id="kpi"><div class="cards">' + ''.join(
        f'<div class="card"><div class="l">{e(l)}</div><div class="v">{e(v)}</div><div class="s">{e(s)}</div></div>' for l, v, s in cards) + '</div></section>'

def changes():
    items = NOTES['changes']
    return ('<section id="v2"><div class="sec-h"><h2>v2 改咗咩（同點解）</h2><span class="note">' + e(NOTES['v2_date']) + '</span></div><div class="panel"><ol class="chg">' +
            ''.join(f'<li><b>{e(a)}</b> {e(b)}</li>' for a, b in items) + '</ol></div></section>')

def history():
    cats = Counter(x['cat'] for x in EV)
    legend = ''.join(f'<span><i style="background:{CAT[k][1]}"></i>{e(CAT[k][0])} {cats[k]}</span>' for k in CAT if cats.get(k))
    stat = []
    for k in CAT:
        xs = [x for x in EV if x['cat'] == k]
        if not xs:
            continue
        dds = [x['dd24'] for x in xs if x['dd24_full'] and x['dd24'] is not None]
        stat.append(f'{CAT[k][0]} {len(xs)}／{sum(1 for x in xs if x["end_x"] >= 5)}／' + (f'−{abs(statistics.median(dds)) * 100:.0f}%' if dds else '—'))
    rows = []
    for x in sorted(EV, key=lambda x: (x['year'], -x['peak_x'])):
        dd = '—' if x['dd24'] is None else (f'−{abs(x["dd24"]) * 100:.0f}%' + ('' if x['dd24_full'] else '*'))
        nm = x['name_then'] if x['name_then'] and x['name_then'] != x['name'] else x['name']
        then = f'<br><span class="note">當時：{e(x["name_then"])}</span>' if x['name_then'] and x['name_then'].lower() != (x['name'] or '').lower() else ''
        rows.append(f'<tr><td>{x["year"]}</td><td><b>{e(x["sym"])}</b> <span class="note">{e(x["name"] or "")}</span>{then}</td>'
                    f'<td><span class="tag" style="background:{CAT[x["cat"]][1]}22;color:{CAT[x["cat"]][1]}">{e(CAT[x["cat"]][0])}</span></td>'
                    f'<td>{money(x["mcap"])}</td><td>{x["peak_x"]:.1f}x</td><td>{x["end_x"]:.1f}x</td><td>{dd}</td><td class="wrapcell">{e(x["driver"])}</td></tr>')
    excl = ''.join(f'<li><b>{e(a)}</b> {e(b)}</li>' for a, b in NOTES['excluded_events'])
    return f'''<section id="study"><div class="sec-h"><h2>① 過去 11 年：邊隻股一年內升過 5 倍</h2><span class="note">上年最後一個交易日收市 → 該年最高日收市 ≥5x · 年初市值 ≥US$5 億 · 實際股價 ≥US$1</span></div>
<div class="panel"><h3 class="h3">按驅動類型（{len(EV)} 個案例）</h3><div class="legend">{legend}</div>
<svg class="chart" id="chart-years" viewBox="0 0 900 260" role="img" aria-label="每年 5x 案例數目按驅動類型"></svg>
<p class="note" style="margin-top:6px">按類型（案例數／年底仍守住 5x／見頂後 24 月中位回落）：{e(" · ".join(stat))}</p>
<p class="note">零案例年份：{e("、".join(map(str, zero_years)) or "無")}。</p>
<h3 class="h3" style="margin-top:14px">每個案例</h3>
<div class="tblwrap"><table id="tbl"><thead><tr><th>年份</th><th>股票</th><th>驅動類型</th><th>年初市值</th><th>年內最高</th><th>年底</th><th>見頂後 24 月最大回落</th><th>點解升</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>
<p class="note" style="margin-top:8px">年初市值＝上年最後交易日實際股價 × 當時 SEC 申報嘅流通股數。「年內最高」用日收市（唔係日內高位）。* 見頂後未夠 24 個月，回落係至今。</p>
<details><summary>點解有啲你記得嘅 10x 股唔喺表入面</summary><ul class="ul">{excl}</ul></details></div></section>'''

GROUP_NAMES = {'mcap': '年初市值', 'price': '實際股價', 'vol': '過去一年波幅（年化）', 'dd52': '較 52 週高位回落', 'r1y': '過去一年回報',
               'sector': '行業（SEC SIC）', 'rev': '最近一季收入按年增長', 'cash/mcap': '現金 ÷ 市值', 'age': '上市年期', 'prior': '上一年最高倍數'}
SECTOR_NAMES = {'bio': '製藥／生物科技', 'medtech_health': '醫療器材／醫療服務', 'hardware_semis': '硬件／半導體', 'software_internet': '軟件／互聯網／電訊',
                'metals_mining': '金屬／採礦', 'energy_utilities': '能源／公用', 'financial': '金融（含 crypto 礦企部分）', 'autos_aero': '汽車／航太', 'other': '其他'}

def label(b):
    g, v = b.split(':', 1)
    if g == 'sector':
        return SECTOR_NAMES.get(v, v)
    return {'none/unreported': '冇收入／未申報', 'na': '無數據', 'other': '<2x', '<1y': '<1 年', '1-3y': '1–3 年', '3y+': '≥3 年'}.get(v, v)

BIN_ORDER = {
    'vol': ['<40%', '40-60%', '60-80%', '80-100%', '100-130%', '130%+', 'na'],
    'mcap': ['0.5-1B', '1-2B', '2-5B', '5-10B', '10-30B', '30B+'],
    'price': ['1-5', '5-10', '10-20', '20-50', '50+'],
    'dd52': ['0-20%', '20-40%', '40-60%', '60-75%', '75%+'],
    'r1y': ['<-60%', '-60..-20%', '-20..+20%', '+20..+100%', '+100%+', 'na'],
    'rev': ['none/unreported', '<0%', '0-25%', '25-50%', '50%+', 'na'],
    'cash/mcap': ['<10%', '10-30%', '30%+', 'na'],
    'age': ['<1y', '1-3y', '3y+'],
    'prior': ['other', '2-5x', '5x+'],
}

def lifts():
    order = ['vol', 'mcap', 'price', 'dd52', 'r1y', 'sector', 'rev', 'cash/mcap', 'age', 'prior']
    by = defaultdict(list)
    for r in A['lifts']:
        by[r['bin'].split(':')[0]].append(r)
    blocks = []
    mx = max(r['rate5'] for r in A['lifts'] if r['n'] >= 200)
    for g in order:
        rs = by.get(g, [])
        if g == 'sector':
            rs = sorted(rs, key=lambda r: -r['rate5'])
        else:
            pos = {v: i for i, v in enumerate(BIN_ORDER[g])}
            rs = sorted(rs, key=lambda r: pos.get(r['bin'].split(':', 1)[1], 99))
        lines = []
        for r in rs:
            w = min(100, 100 * r['rate5'] / mx) if mx else 0
            thin = r['n'] < 200
            lines.append(f'<div class="lr{" thin" if thin else ""}"><span class="ll">{e(label(r["bin"]))}</span><span class="lb"><i style="width:{w:.1f}%"></i><em style="left:{min(100, 100 * base5 / mx):.1f}%"></em></span>'
                         f'<span class="lv">{pct(r["rate5"], 2)}</span><span class="lx">{r["lift5"]:.1f}x</span><span class="ln">{r["k5"]}／{r["n"]:,}</span></div>')
        blocks.append(f'<div class="lg"><h4>{e(GROUP_NAMES[g])}</h4>{"".join(lines)}</div>')
    grad = A['size_gradient']
    gorder = ['0.1-0.3B', '0.3-0.5B', '0.5-1B', '1-2B', '2-5B', '5-10B', '10B+']
    gl = ' · '.join(f'{k.replace("B", "B")}：{pct(grad[k]["rate5"], 2)}（{grad[k]["k5"]}／{grad[k]["n"]:,}）' for k in gorder if k in grad)
    find = ''.join(f'<li>{x}</li>' for x in NOTES['lift_findings'])
    return f'''<section id="lift"><div class="sec-h"><h2>② 準則有冇用？用全市場驗證，唔係淨係睇贏家</h2><span class="note">{n_rows:,} 個「股票 × 年份」· 基礎機率 {pct(base5, 2)}（灰線）</span></div>
<div class="panel"><p>v1 只係望住 124 隻贏家搵共同點（例如「64% 起點低過 US$10」）——但如果全市場本身都有一半股價低過 US$10，呢個「特徵」就冇意義。v2 將每個準則放返入<b>全部合資格股票</b>入面計：每一格嘅 5x 命中率同基礎機率比較（lift）。</p>
<div class="lgrid">{"".join(blocks)}</div>
<p class="note">每行：類別 · 5x 命中率 · 相對基礎機率倍數 · 案例／樣本。樣本少於 200 嘅行以淺色顯示。</p>
<ul class="ul" style="margin-top:10px">{find}</ul>
<p class="note" style="margin-top:6px">市值梯度（包括 US$1–5 億細價股，倖存者偏差較大，只供參考）：{e(gl)}</p></div></section>'''

def model():
    w = [(n, v) for n, v in A['weights']]
    pos = [x for x in w if x[1] > 0][:8]
    neg = sorted([x for x in w if x[1] < 0], key=lambda t: t[1])[:6]
    wl = lambda xs: ''.join(f'<li>{e(GROUP_NAMES[n.split(":")[0]])}：{e(label(n))} <span class="note">（{"+" if v > 0 else "−"}{abs(v):.2f}）</span></li>' for n, v in xs)
    top_rows = ''.join(f'<tr><td>最高 {t["frac"] * 100:.0f}%</td><td>{t["n"]:,}</td><td>{t["k5"]}</td><td>{pct(t["rate5"], 1)}</td><td>{t["rate5"] / A["oos_base5"]:.1f}x</td><td>{t["k10"]}</td><td>{t["median_end_x"]:.2f}x</td><td>{t["mean_end_x"]:.2f}x</td></tr>' for t in A['oos_top'])
    prow = ''.join(f'<tr><td>{p["year"]}</td><td>{p["top20_hits5"]}</td><td>{p["top20_median_end_x"]:.2f}x</td><td>{p["top20_mean_end_x"]:.2f}x</td><td>{p["univ_median_end_x"]:.2f}x</td><td>{p["univ_mean_end_x"]:.2f}x</td><td class="wrapcell note">{e(", ".join(s for s, pk, en, *_ in p["top20"] if pk >= 5) or "—")}</td></tr>' for p in port)
    return f'''<section id="model"><div class="sec-h"><h2>③ 合埋變成一個模型：回測結果</h2><span class="note">邏輯迴歸 · 只用當年 12 月之前已知嘅數據 · 2019–2026 每年用之前年份訓練、該年測試</span></div>
<div class="grid2"><div class="panel"><h3 class="h3">樣本外（2019–2026）：模型排名有冇用</h3>
<p>AUC <b>{A["oos_auc5"]:.2f}</b>（0.5＝亂揀，1＝完美）。按模型機率排名，每年揀最高嘅一截：</p>
<div class="tblwrap"><table class="mini"><thead><tr><th>每年揀</th><th>股票年</th><th>5x</th><th>命中率</th><th>vs 基礎</th><th>10x</th><th>年底中位</th><th>年底平均</th></tr></thead><tbody>{top_rows}</tbody></table></div>
<p class="note">年底倍數＝12 月 31 日持有到下年 12 月 31 日。中位數低過 1x＝大部分都輸錢；平均數靠極少數爆升拉高。</p>
<svg class="chart" id="chart-cal" viewBox="0 0 440 220" role="img" aria-label="模型預測機率 vs 實際 5x 比率（十分位）"></svg>
<p class="note">樣本外十分位（已校準）：藍＝模型預測機率，紅＝實際 5x 比率。第 1 十分位最高分。</p></div>
<div class="panel"><h3 class="h3">模型最睇重嘅特徵（全樣本擬合）</h3><p class="note">正數＝提高 5x 機率，負數＝降低（log-odds，同一組別內比較）</p>
<ul class="ul">{wl(pos)}</ul><ul class="ul" style="margin-top:8px">{wl(neg)}</ul>
<p style="margin-top:10px">{NOTES["model_takeaway"]}</p></div></div>
<div class="panel"><h3 class="h3">如果每年 12 月 31 日買模型最高 20 隻（等權），持有一年</h3>
<div class="tblwrap"><table class="mini"><thead><tr><th>年份</th><th>20 隻入面 5x</th><th>Top 20 中位</th><th>Top 20 平均</th><th>全市場中位</th><th>全市場平均</th><th>當中 5x 嘅股</th></tr></thead><tbody>{prow}</tbody></table></div>
<p class="note" style="margin-top:6px">{NOTES["portfolio_note"]}</p></div></section>'''

def picks():
    cards = []
    for i, p in enumerate(PICKS, 1):
        cat = CAT[p['cat']]
        cats = ''.join(f'<li>{c}</li>' for c in p['catalysts'])
        src = ' · '.join(f'<a href="{e(u)}" target="_blank" rel="noopener">{e(t)}</a>' for t, u in p['sources'])
        gates = ' '.join(f'<span class="gate {"ok" if ok else "no"}">{"✓" if ok else "✕"} {e(t)}</span>' for t, ok in p['gates'])
        cards.append(f'''<div class="pick" id="c-{e(p["sym"])}"><div class="pp"><b>{pct(p["p5"], 1)}</b><span>P(≥5x)</span><span>P(≥10x) {pct(p["p10"], 1)}</span></div><h3>{i}. {e(p["sym"])} — {e(p["name"])}</h3>
<span class="tag" style="background:{cat[1]}22;color:{cat[1]}">{e(p["tag"])}</span> <b>{money(p["mcap"])}</b> <span class="note">US${p["price"]:.2f} · 波幅 {p["vol"] * 100:.0f}% · 較高位 {p["dd52"] * 100:.0f}% · 模型排名 #{p["rank"]}</span>
<div class="gates">{gates}</div>
<dl><dt>論點</dt><dd>{p["thesis"]}</dd><dt>2027 催化劑（有日期）</dt><dd><ul>{cats}</ul></dd><dt>資金</dt><dd>{p["funding"]}</dd>
<dt>Kill-switch</dt><dd>{p["kill"]}</dd><dt>來源</dt><dd>{src}</dd></dl></div>''')
    v1rows = ''.join(f'<tr><td><b>{e(x["sym"])}</b></td><td>{e(x["v1"])}</td><td>{e(x["status"])}</td><td>{pct(x["p5"], 1) if x.get("p5") is not None else "—"}</td><td class="wrapcell">{x["why"]}</td></tr>' for x in V1)
    near = ''.join(f'<li><b>{e(a)}</b> {b}</li>' for a, b in NOTES['near_misses']) + gate_fail_items(CAND, CUT)
    return f'''<section id="picks"><div class="sec-h"><h2>④ 5x 版：2027 Top 10</h2><span class="note">{e(NOTES["prices_asof"])}</span></div>
<div class="panel"><p>{NOTES["picks_method"]}</p></div>
<div class="picks">{"".join(cards)}</div>
<div class="panel" style="margin-top:14px"><h3 class="h3">v1 嘅 10 隻：v2 點處理</h3><div class="tblwrap"><table class="mini"><thead><tr><th>股票</th><th>v1 排名</th><th>v2</th><th>模型 P(≥5x)</th><th>原因</th></tr></thead><tbody>{v1rows}</tbody></table></div></div>
<div class="panel"><h3 class="h3">差少少入圍／刻意唔揀</h3><ul class="ul">{near}</ul></div></section>'''

def playbook():
    p5s = [p['p5'] for p in PICKS]
    p10s = [p['p10'] for p in PICKS]
    any5 = 1 - __import__('math').prod(1 - x for x in p5s)
    any10 = 1 - __import__('math').prod(1 - x for x in p10s)
    pb = ''.join(f'<li>{x}</li>' for x in NOTES['playbook'])
    return f'''<section id="playbook"><div class="sec-h"><h2>⑥ 期望值同紀律</h2></div><div class="panel"><div class="grid2">
<div><h3 class="h3">數學現實（用模型機率，唔係估）</h3><ul class="ul">
<li>10 隻平均 P(≥5x) {pct(statistics.mean(p5s), 1)}、P(≥10x) {pct(statistics.mean(p10s), 1)}；假設互相獨立，<b>至少 1 隻 5x 嘅機率約 {pct(any5, 0)}</b>，至少 1 隻 10x 約 {pct(any10, 0)}。</li>
<li>{NOTES["ev_line"]}</li>
<li>3x 版 10 隻：預期 {X3['exp_t']:.1f} 隻曾升 3x；假設互相獨立，<b>至少 1 隻曾升 3x 約 {pct(X3['any_t'], 0)}</b>，至少 1 隻年底仍守住 3x 約 {pct(X3['any_h'], 0)}。</li>
<li>歷史 5x 案例見頂後 24 個月中位回落 {abs(dd_med) * 100:.0f}%，{dd_half}／{len(dd_full)} 跌超過一半——呢個 list 唔係 buy-and-hold。</li>
</ul></div><div><h3 class="h3">紀律</h3><ul class="ul">{pb}</ul></div></div></div></section>'''

def method():
    src = ''.join(f'<li>{x}</li>' for x in NOTES['method'])
    lim = ''.join(f'<li>{x}</li>' for x in NOTES['limits'])
    return f'''<section id="method"><div class="sec-h"><h2>資料來源同方法</h2></div><div class="panel">
<details open><summary>數據同定義</summary><ul class="ul">{src}</ul></details><details><summary>限制</summary><ul class="ul">{lim}</ul></details>
<p class="note" style="margin-top:8px">研究示範，唔構成投資建議。</p></div></section>'''

def gate_fail_items(cand, cut, ext=None, limit=12):
    groups = {'size': [], 'liq': [], 'fund': [], 'new': [], 'ext': []}
    for c in sorted(cand.values(), key=lambda c: c['rank']):
        if c['rank'] > cut:
            break
        _, ok = funded(c)
        if c['mcap'] > 1e10: groups['size'].append(c['sym'])
        elif c['dollar_vol'] < 5e6: groups['liq'].append(c['sym'])
        elif not ok: groups['fund'].append(c['sym'])
        elif c['vol'] is None: groups['new'].append(c['sym'])
        elif ext and ext[c['sym']] > cut: groups['ext'].append(f"{c['sym']}（副模型 #{ext[c['sym']]}）")
    names = {'size': '市值 >US$100 億', 'liq': '日均成交 <US$500 萬', 'fund': '資金少過 4 季', 'new': '上市未夠 60 個交易日', 'ext': '副模型唔喺前 5%'}
    out = ''
    for k, v in groups.items():
        if v:
            more = f' 等 {len(v)} 隻' if len(v) > limit else ''
            out += f'<li><b>{names[k]}：</b>{e("、".join(v[:limit]))}{more}</li>'
    return out

def picks3():
    why = ''.join(f'<li>{x}</li>' for x in NOTES['x3_why'])
    brows, lo = '', 0.0
    for b in A3['bands']:
        lab = f'前 {100 * b["upto"]:g}%' if lo == 0 else f'{100 * lo:g}–{100 * b["upto"]:g}%'
        brows += f'<tr><td>{lab}</td><td>{b["n"]:,}</td><td>{b["touch"]}</td><td>{b["hold"]}</td><td><b>{pct(b["p_touch"], 1)}</b></td><td>{pct(b["p_hold"], 1)}</td></tr>'
        lo = b['upto']
    prow = ''.join(f'<tr><td>{p["year"]}</td><td>{p["top20_hits5"]}</td><td>{p["top20_hold"]}</td><td>{p["top20_median_end_x"]:.2f}x</td><td>{p["top20_mean_end_x"]:.2f}x</td><td>{p["univ_mean_end_x"]:.2f}x</td></tr>' for p in A3['portfolio'])
    srows = ''.join(f'<tr><td>{lab}</td><td>{n}</td><td>{t}</td><td>{h}</td></tr>' for lab, (n, t, h) in X3['size'].items())
    trows = ''
    for i, r in enumerate(P3['rows'], 1):
        c = CAND3[r['sym']]
        link = f'#c3-{r["sym"]}' if r['sym'] in P3['cards'] else f'#c-{r["sym"]}'
        trows += (f'<tr><td>{i}</td><td><a href="{link}"><b>{e(r["sym"])}</b></a> <span class="note">{e(r["name"])}</span></td><td><b>{pct(c["b_touch"], 1)}</b></td><td>{pct(c["b_hold"], 1)}</td>'
                  f'<td>{pct(c["b_x5"], 1)}</td><td>{money(c["mcap"])}</td><td>US${c["price"]:.2f}</td><td>#{c["rank"]}</td><td class="wrapcell">{e(r["event"])}</td><td class="wrapcell note">{e(r["risk"])}</td></tr>')
    cards = []
    for sym, p in P3['cards'].items():
        c = CAND3[sym]; cat = CAT[p['cat']]
        _, ok = funded(c)
        gates = [(f"3x 模型 #{c['rank']}／{N3:,}（前 5%）", c['rank'] <= CUT3), (f"副模型 #{EXT3[sym]}", EXT3[sym] <= CUT3),
                 (f"日均成交 US${c['dollar_vol'] / 1e6:.0f}M", c['dollar_vol'] >= 5e6), (fund_text(c), ok), (p['catalyst_ok'], True)]
        g = ' '.join(f'<span class="gate {"ok" if okk else "no"}">{"✓" if okk else "✕"} {e(t)}</span>' for t, okk in gates)
        cats = ''.join(f'<li>{x}</li>' for x in p['catalysts'])
        src = ' · '.join(f'<a href="{e(u)}" target="_blank" rel="noopener">{e(t)}</a>' for t, u in p['sources'])
        cards.append(f'''<div class="pick" id="c3-{e(sym)}"><div class="pp"><b>{pct(c["b_touch"], 1)}</b><span>P(曾升 3x)</span><span>年底守住 {pct(c["b_hold"], 1)}</span></div><h3>{e(sym)} — {e(p["name"])}</h3>
<span class="tag" style="background:{cat[1]}22;color:{cat[1]}">{e(p["tag"])}</span> <b>{money(c["mcap"])}</b> <span class="note">US${c["price"]:.2f} · 波幅 {c["vol"] * 100:.0f}% · 較高位 {c["dd52"] * 100:.0f}%</span>
<div class="gates">{g}</div>
<dl><dt>論點</dt><dd>{p["thesis"]}</dd><dt>2027 催化劑（有日期）</dt><dd><ul>{cats}</ul></dd><dt>資金</dt><dd>{p["funding"]}</dd>
<dt>Kill-switch</dt><dd>{p["kill"]}</dd><dt>來源</dt><dd>{src}</dd></dl></div>''')
    near = ''.join(f'<li><b>{e(a)}</b> {b}</li>' for a, b in NOTES['x3_near']) + gate_fail_items(CAND3, CUT3, EXT3)
    return f'''<section id="picks3"><div class="sec-h"><h2>⑤ 3x 版：2027 年最有機會升 3 倍嘅 10 隻</h2><span class="note">{e(NOTES["prices_asof"])}</span></div>
<div class="grid2"><div class="panel"><h3 class="h3">點解要 3x 版</h3><ul class="ul">{why}</ul></div>
<div class="panel"><h3 class="h3">樣本外：每年模型排名 vs 實際結果（2019–2026）</h3><div class="tblwrap"><table class="mini fit"><thead><tr><th>每年排名</th><th>股票年</th><th>曾升 3x</th><th>年底守住</th><th>P(曾升 3x)</th><th>P(年底守住)</th></tr></thead><tbody>{brows}</tbody></table></div>
<p class="note" style="margin-top:6px">相鄰組別如果倒轉（樣本細嘅噪音）就合併成同一個機率。2027 年每隻股按佢喺 {N3:,} 隻入面嘅排名，用返呢個比率。</p></div></div>
<div class="grid2"><div class="panel"><h3 class="h3">每年 12 月 31 日買 3x 模型最高 20 隻（等權），持有一年</h3><div class="tblwrap"><table class="mini fit"><thead><tr><th>年份</th><th>曾升 3x</th><th>年底守住</th><th>Top 20 中位</th><th>Top 20 平均</th><th>全市場平均</th></tr></thead><tbody>{prow}</tbody></table></div>
<p class="note" style="margin-top:6px">複合 {X3["port_cum"]:.2f}x vs 全市場等權 {X3["univ_cum"]:.2f}x。跑輸大市嘅年份：{"、".join(str(p["year"]) for p in A3["portfolio"] if p["top20_mean_end_x"] < p["univ_mean_end_x"])}。</p></div>
<div class="panel"><h3 class="h3">樣本外 Top 20 入選股：按年初市值</h3><div class="tblwrap"><table class="mini fit"><thead><tr><th>年初市值</th><th>入選次數</th><th>曾升 3x</th><th>年底守住</th></tr></thead><tbody>{srows}</tbody></table></div>
<p class="note" style="margin-top:6px">所以 3x 名單同 5x 一樣限 US$100 億以下。</p></div></div>
<div class="panel"><p>{NOTES["x3_method"]}</p></div>
<div class="panel"><h3 class="h3">3x Top 10</h3><div class="tblwrap"><table id="tbl3"><thead><tr><th>#</th><th>股票</th><th>P(曾升 3x)</th><th>P(年底守住)</th><th>P(≥5x)</th><th>市值</th><th>股價</th><th>3x 排名</th><th>2027 有日期事件</th><th>主要風險</th></tr></thead><tbody>{trows}</tbody></table></div>
<p class="note" style="margin-top:6px">預期 {X3["exp_t"]:.1f} 隻曾升 3x、{X3["exp_h"]:.1f} 隻年底仍守住；假設互相獨立，至少 1 隻曾升 3x 約 {pct(X3["any_t"], 0)}，至少 1 隻年底守住約 {pct(X3["any_h"], 0)}。同 5x 名單重疊嘅 {len(P3["rows"]) - len(P3["cards"])} 隻詳情見上面 ④ 嘅卡（撳股票代號跳過去）；下面係 3x 先有嘅 {len(P3["cards"])} 隻。</p></div>
<div class="picks">{"".join(cards)}</div>
<div class="panel" style="margin-top:14px"><h3 class="h3">3x 版：差少少入圍／刻意唔揀</h3><ul class="ul">{near}</ul></div></section>'''

# ---------- numbers shared by text placeholders ----------
_t2 = next(t for t in A['oos_top'] if t['frac'] == 0.02)
_t5 = next(t for t in A['oos_top'] if t['frac'] == 0.05)
_t32 = next(t for t in A3['oos_top'] if t['frac'] == 0.02)
_p3 = A3['portfolio']
_size = {'<US$20 億': [0, 0, 0], 'US$20–100 億': [0, 0, 0], 'US$100–300 億': [0, 0, 0], '≥US$300 億': [0, 0, 0]}
for _p in _p3:
    for _sym, _pk, _en, _m in _p['top20']:
        _k = '<US$20 億' if _m < 2e9 else 'US$20–100 億' if _m < 1e10 else 'US$100–300 億' if _m < 3e10 else '≥US$300 億'
        _size[_k][0] += 1; _size[_k][1] += _pk >= 3; _size[_k][2] += _en >= 3
_rows3 = [CAND3[r['sym']] for r in P3['rows']]
X3 = {'port_cum': math.prod(p['top20_mean_end_x'] for p in _p3), 'univ_cum': math.prod(p['univ_mean_end_x'] for p in _p3),
      'beat': sum(p['top20_mean_end_x'] > p['univ_mean_end_x'] for p in _p3), 'size': _size,
      'exp_t': sum(c['b_touch'] for c in _rows3), 'exp_h': sum(c['b_hold'] for c in _rows3),
      'any_t': 1 - math.prod(1 - c['b_touch'] for c in _rows3), 'any_h': 1 - math.prod(1 - c['b_hold'] for c in _rows3)}
_b0 = A3['bands'][0]
_z = 1.96; _ph = _b0['touch'] / _b0['n']; _den = 1 + _z * _z / _b0['n']
_ctr = (_ph + _z * _z / (2 * _b0['n'])) / _den; _hw = _z * math.sqrt(_ph * (1 - _ph) / _b0['n'] + _z * _z / (4 * _b0['n'] ** 2)) / _den
_big = [v for k, v in _size.items() if k in ('US$100–300 億', '≥US$300 億')]
TOK = {
    'N_ROWS': f'{n_rows:,}', 'N_EV': str(len(EV)), 'N_EV10': str(A['n_events10']), 'BASE5': pct(base5, 2),
    'N_SCORED': f'{N2027:,}', 'TOP5_N': str(CUT), 'TOP5_RATE': pct(_t5['rate5'], 1), 'RATIO10': pct(A['ratio10'], 0),
    'TOP2_MEAN': f"{_t2['mean_end_x']:.2f}x", 'TOP2_MED': f"{_t2['median_end_x']:.2f}x",
    'PORT_CUM': f'{port_cum:.2f}x', 'UNIV_CUM': f'{univ_cum:.2f}x', 'PORT_MEDLT1': str(sum(p['top20_median_end_x'] < 1 for p in port)),
    'PORT_HITS': str(sum(p['top20_hits5'] for p in port)),
    'PEAK_LATE': str(sum(1 for x in EV if x['peak_day'][5:7] in ('11', '12'))), 'DD_MED': f'{abs(dd_med) * 100:.0f}%',
    'N3_EV': str(A3['n_events5']), 'N3_HOLD': str(A3['n_hold']), 'BASE3': pct(A3['base5'], 2), 'HOLD3': pct(A3['n_hold'] / A3['n_rows'], 2),
    'B3_TOP_N': str(_b0['n']), 'B3_TOP_T': pct(_b0['p_touch'], 1), 'B3_TOP_H': pct(_b0['p_hold'], 1),
    'B3_TOP_CI': f'{100 * (_ctr - _hw):.0f}–{100 * (_ctr + _hw):.0f}%', 'T3_2': pct(_t32['rate5'], 1),
    'PORT3_CUM': f"{X3['port_cum']:.2f}x", 'UNIV3_CUM': f"{X3['univ_cum']:.2f}x", 'PORT3_BEAT': str(X3['beat']),
    'SIZE_BIG_N': str(sum(v[0] for v in _big)), 'SIZE_BIG_T': str(sum(v[1] for v in _big)),
}
_L5 = {r['bin']: r for r in A['lifts']}
_L3 = {r['bin']: r for r in A3['lifts']}
def _lift(tab, b, f):
    r = tab[b]
    return {'n': f"{r['n']:,}", 'k': str(r['k5']), 'r1': pct(r['rate5'], 1), 'r2': pct(r['rate5'], 2), 'x0': f"{r['lift5']:.0f}", 'x1': f"{r['lift5']:.1f}"}[f]
def _tok(m):
    k = m.group(1)
    if '|' in k:
        kind, *rest = k.split('|')
        if kind == 'R': return str(CAND[rest[0]]['rank'])
        if kind == 'R3': return str(CAND3[rest[0]]['rank'])
        if kind == 'L': return _lift(_L5, rest[0], rest[1])
        if kind == 'L3': return _lift(_L3, rest[0], rest[1])
        raise KeyError(k)
    return TOK[k]
def fill(x):
    if isinstance(x, str): return re.sub(r'\{\{([^}]+)\}\}', _tok, x)
    if isinstance(x, list): return [fill(v) for v in x]
    if isinstance(x, dict): return {k: fill(v) for k, v in x.items()}
    return x
NOTES.update(fill(NOTES)); P3.update(fill(P3))
PICKS[:] = fill(PICKS); V1[:] = fill(V1)

ev_json = json.dumps([{'year': x['year'], 'cat': x['cat']} for x in EV], separators=(',', ':'))
cal_json = json.dumps([[round(a, 5), round(b, 5)] for a, b in A['oos_cal_deciles']])
EXTRA_CSS = '''header b,header strong{color:#fff}.card .l{text-transform:none;letter-spacing:.02em}.h3{font-size:16px;margin-bottom:8px}.ul{margin:4px 0 0 18px}.chg{margin-left:20px}.chg li{margin:4px 0}
.wrapcell{white-space:normal!important;min-width:220px}td.wrapcell{white-space:normal}
.lgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(340px,100%),1fr));gap:12px 20px;margin-top:10px}
.lg h4{font-size:14px;color:var(--ink);margin:4px 0 4px}.lr{display:grid;grid-template-columns:minmax(92px,1.1fr) 2fr 52px 40px 74px;gap:6px;align-items:center;font-size:12.5px;line-height:1.9}
.lr.thin{opacity:.55}.ll{color:var(--ink);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.lb{position:relative;height:10px;background:#f1efe9;border-radius:3px}
.lb i{position:absolute;left:0;top:0;bottom:0;background:var(--theme);border-radius:3px}.lb em{position:absolute;top:-3px;bottom:-3px;width:2px;background:#667685}
.lv{text-align:right;font-variant-numeric:tabular-nums}.lx{text-align:right;color:var(--muted);font-variant-numeric:tabular-nums}.ln{text-align:right;color:var(--muted);font-size:11.5px;font-variant-numeric:tabular-nums}
table.mini{min-width:560px;font-size:13px}table.mini.fit{min-width:0}table.mini.fit td,table.mini.fit th{padding:7px 6px}table.mini td{white-space:nowrap}
.pick .pp{float:right;text-align:right;line-height:1.1}.pick .pp b{display:block;font-size:22px;color:var(--navy)}.pick .pp span{display:block;font-size:11px;color:var(--muted)}
.gates{margin:8px 0 0;display:flex;flex-wrap:wrap;gap:6px}.gate{font-size:11.5px;padding:1px 7px;border-radius:999px;border:1px solid var(--line)}.gate.ok{color:var(--down);background:#1a7f5c12}.gate.no{color:var(--up);background:#c0392b12}
@media (max-width:420px){.lr{grid-template-columns:84px 1fr 48px 36px;}.ln{display:none}}'''

page = f'''<!DOCTYPE html>
<html lang="zh-HK">
<head>
<script src="../assets/site-analytics.js" defer></script>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{e(NOTES["title"])} | Demo Lab</title>
<link rel="canonical" href="https://peteragility.github.io/demo/tenx-stocks-2027/">
<meta name="description" content="{e(NOTES["description"])}">
<meta property="og:type" content="website">
<meta property="og:title" content="{e(NOTES["title"])}">
<meta property="og:description" content="{e(NOTES["og_description"])}">
<meta property="og:url" content="https://peteragility.github.io/demo/tenx-stocks-2027/">
<meta property="og:image" content="https://peteragility.github.io/demo/assets/demo-preview.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{e(NOTES["title"])}">
<style>
{CSS}
{EXTRA_CSS}
</style>
</head>
<body>
<header><div class="wrap">
<div class="kicker">US Equities · 5–10x in one year · 2016–2026 → 2027 · v2（回測版）</div>
<h1>{e(NOTES["h1"])}</h1>
<p class="tagline">{NOTES["tagline"]}</p>
<div class="header-actions"><a href="../">← Demo home</a><a class="cta" href="#picks">5x Top 10 ↓</a><a class="cta" href="#picks3">3x Top 10 ↓</a><a href="#lift">準則驗證</a><a href="#model">回測</a></div>
</div></header>
<main class="wrap">
<div class="warn">{NOTES["disclaimer"]}</div>
{kpis()}
{changes()}
{history()}
{lifts()}
{model()}
{picks()}
{picks3()}
{playbook()}
{method()}
</main>
<footer><div class="wrap">Demo Lab · 數據：Nasdaq Trader、Yahoo Finance、SEC EDGAR（XBRL frames、submissions）、FDA、公司公告 · v1 2026 年 12 月 18 日 · v2 {e(NOTES["v2_date"])} · <a href="../">← Demo home</a></div></footer>
<script type="application/json" id="ev">{ev_json}</script>
<script type="application/json" id="cal">{cal_json}</script>
<script>
(function(){{"use strict";
var E=JSON.parse(document.getElementById('ev').textContent),CAL=JSON.parse(document.getElementById('cal').textContent);
var NS='http://www.w3.org/2000/svg',C={json.dumps({k: v[1] for k, v in CAT.items()})},N={json.dumps({k: v[0] for k, v in CAT.items()}, ensure_ascii=False)},K={json.dumps(list(CAT))};
function el(n,a,p){{var x=document.createElementNS(NS,n);for(var k in a)x.setAttribute(k,a[k]);p.appendChild(x);return x;}}
var tip=document.getElementById('tip');
function show(ev,t){{tip.style.display='block';tip.textContent=t;tip.style.left=(ev.clientX+12)+'px';tip.style.top=(ev.clientY-30)+'px';}}
function hide(){{tip.style.display='none';}}
var svg=document.getElementById('chart-years'),W=900,H=260,L=40,R=14,T=14,B=30,years=[];for(var y=2016;y<=2026;y++)years.push(y);
var cnt={{}};K.forEach(function(k){{cnt[k]={{}};years.forEach(function(y){{cnt[k][y]=0;}});}});E.forEach(function(x){{cnt[x.cat][x.year]+=1;}});
var tot=years.map(function(y){{return K.reduce(function(a,k){{return a+cnt[k][y];}},0);}}),max=Math.max.apply(null,tot)+1,bw=(W-L-R)/years.length,step=max>12?Math.ceil(max/6):1;
for(var v=0;v<=max;v+=step){{var yy=H-B-(H-T-B)*v/max;el('line',{{x1:L,x2:W-R,y1:yy,y2:yy,stroke:'#ecebe6'}},svg);el('text',{{x:L-6,y:yy+4,'text-anchor':'end','font-size':11,fill:'#667683'}},svg).textContent=v;}}
years.forEach(function(y,i){{var acc=0;K.forEach(function(k){{var c=cnt[k][y];if(!c)return;var hh=(H-T-B)*c/max;var r=el('rect',{{x:L+i*bw+8,y:H-B-acc-hh,width:bw-16,height:hh,fill:C[k]}},svg);
r.addEventListener('mousemove',function(ev){{show(ev,y+' · '+N[k]+'：'+c+' 隻');}});r.addEventListener('mouseleave',hide);acc+=hh;}});
el('text',{{x:L+i*bw+bw/2,y:H-10,'text-anchor':'middle','font-size':12,fill:'#3b4854'}},svg).textContent=y;}});
var c2=document.getElementById('chart-cal'),w2=440,h2=220,l2=44,b2=28,t2=10,r2=10,m2=Math.max.apply(null,CAL.map(function(d){{return Math.max(d[0],d[1]);}}))*1.1,bw2=(w2-l2-r2)/CAL.length;
for(var i=0;i<=4;i++){{var v2=m2*i/4,y2=h2-b2-(h2-t2-b2)*i/4;el('line',{{x1:l2,x2:w2-r2,y1:y2,y2:y2,stroke:'#ecebe6'}},c2);el('text',{{x:l2-4,y:y2+4,'text-anchor':'end','font-size':10,fill:'#667683'}},c2).textContent=(v2*100).toFixed(1)+'%';}}
CAL.forEach(function(d,i){{var x=l2+i*bw2;[[0,'#1f6feb'],[1,'#c0392b']].forEach(function(s,j){{var hh=(h2-t2-b2)*d[s[0]]/m2;var r=el('rect',{{x:x+4+j*(bw2-8)/2,y:h2-b2-hh,width:(bw2-8)/2-1,height:hh,fill:s[1]}},c2);
r.addEventListener('mousemove',function(ev){{show(ev,'第 '+(i+1)+' 十分位 · '+(j?'實際 ':'預測 ')+(d[s[0]]*100).toFixed(2)+'%');}});r.addEventListener('mouseleave',hide);}});
el('text',{{x:x+bw2/2,y:h2-10,'text-anchor':'middle','font-size':10,fill:'#3b4854'}},c2).textContent=i+1;}});
}})();
</script>
<div id="tip" style="display:none;position:fixed;background:#14202b;color:#fff;padding:4px 8px;border-radius:4px;font-size:12px;pointer-events:none;z-index:9"></div>
</body>
</html>
'''
open(OUT, 'w', encoding='utf-8').write(page)
print('wrote', OUT, len(page))
