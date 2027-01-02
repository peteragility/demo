#!/bin/bash
# Regenerate manifest.json from demo/ directory, then push to GitHub Pages.
# Usage: ./demo-push.sh "commit message" index.html assets/example.js
set -e
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
message="${1:-demo update $(date +%F\ %H:%M)}"
if [ "$#" -gt 0 ]; then shift; fi

python3 - <<'PYEOF'
import os, json, datetime

META = {
  'databricks-sizing/':('Databricks Sizing Desk','Size data, analytics and AI workloads from a few inputs, with regional prices across AWS, Azure and Google Cloud','Featured','#ee684e'),
  'sandbox-compare/':('Agent Sandbox Comparison','VMs, containers and isolation boundaries: vendors and open source side by side','Work','#58a6ff'),
  'lakebase-compete-calculator/':('Lakebase Calculator','Estimate Lakebase monthly costs against Aurora, RDS, Azure, Cloud SQL and ClickHouse','Featured','#3fb950'),
  'lakebase-field-guide/':('Lakebase Field Guide','Where Lakebase fits, what to say and how to prove it: simple view for AEs, comprehensive view for SAs','Work','#f7b731'),
  'aidecide-arena/':('AI Arena','Two decision models face off in Snake and Tic-Tac-Toe. Inspect every model move','AI','#FF3621'),
  'security-risk/': ('Security Risk Watch','High-risk vulnerabilities from the last 30 days, recommended actions and a six-month archive','Featured','#ff8b78'),
  'llm-pricing/':      ('LLM Token Pricing','Compare model APIs, cache rates, tiers and regions across providers and cloud platforms','Featured','#ff6b35'),
  'lakehouse-quest.html':('Lakehouse Quest','Databricks exam practice as a quest: questions, traps and revision notes','Interactive','#4ecdc4'),
  'neon-orbit.html':   ('Neon Orbit','A one-button gravity game. Jump between orbits and climb as high as you can','Interactive','#4ecdc4'),
  'aws-reinvent-2026/': ('AWS re:Invent 2026 for Databricks','Key AWS data announcements from re:Invent 2026, with launch status and the Databricks angle for each','Work','#ff6b35'),
  'hk-property-trend/':('HK Property Trend 20Y','Hong Kong home prices over 20 years: territory-wide index, HK/Kowloon/NT by unit class, rents, volumes and a quick-quote estimator (RVD open data)','Hong Kong','#e0a83a'),
  'chaoshan-2027/':('Koon 一家潮汕親子 4 天','2 大 2 細：西九龍高鐵直達汕頭，小公園、牛肉火鍋、南澳島、潮州古城、普寧溫泉；逐小時時間表、預算、清單','Travel','#0b6e4f'),
  'el-nino-mechanism/':('聖嬰機制互動解說','El Niño 六步互動剖面圖：信風、暖水庫、凱爾文波、正回饋、全球效應與反聖嬰鐘擺','Science','#4fa8ff'),
  'taiwan-trip-2026/':('陳家臺灣行程 2026','12/22–12/26 四人行程：松菸、淡水日落、阿里山、嘉義聖誕、高雄，逐小時時間表＋交通＋清單','Travel','#c8102e'),
  'y2026-recap/':('2026 年度回顧','全球科技、國際大事、香港新聞各 Top 10，逐條附日期、摘要同來源（截至 24/12/2026）','News','#1f5fd1'),
  'tenx-stocks-2027/':('5x/10x Stocks: 2016–2026 Evidence, 2027 Watchlist','68 one-year 5x and 324 3x moves sized at each year start, which criteria really predict them, walk-forward backtests, and 2027 5x and 3x watchlists with model odds and checked catalysts','Hong Kong','#c0392b'),
}

CATEGORIES = {
  'databricks-sizing/': 'Tools', 'aidecide-arena/': 'Interactive', 'lakebase-compete-calculator/': 'Tools',
  'lakebase-field-guide/': 'Guides', 'lakehouse-quest.html': 'Interactive',
  'security-risk/': 'Tools', 'llm-pricing/': 'Tools', 'neon-orbit.html': 'Interactive', 'sandbox-compare/': 'Guides', 'aws-reinvent-2026/': 'Guides', 'hk-property-trend/': 'Tools', 'tenx-stocks-2027/': 'Tools', 'taiwan-trip-2026/': 'Guides', 'y2026-recap/': 'Guides',  'chaoshan-2027/': 'Guides', 'el-nino-mechanism/': 'Interactive',
}
FEATURED = {'security-risk/', 'databricks-sizing/', 'lakebase-compete-calculator/', 'lakebase-field-guide/', 'llm-pricing/'}
# Earlier paths of renamed pages: they redirect, stay off the homepage and keep their recorded visits.
ALIASES = {'lakebase-field-guide/': ['lakebase-objection-faq/']}
REDIRECTS = {old for olds in ALIASES.values() for old in olds}

pages = []
for name in sorted(os.listdir('.')):
    if name.startswith(('.', '_')) or name in ('logs',) or name.endswith(('.mp3', '.sh')):
        continue
    path = name + ('/' if os.path.isdir(name) else '')
    if path in ('index.html', 'penang-trip/', 'tongjian/') or path in REDIRECTS:
        continue
    ok = (os.path.isfile(name) and name.endswith('.html')) or (os.path.isdir(name) and os.path.exists(os.path.join(name, 'index.html')))
    if not ok:
        continue
    if path in META:
        t, d, tag, c = META[path]
        pages.append({'path': path, 'title': t, 'desc': d, 'tag': tag, 'color': c})
    else:
        # new page not in META: auto-list with generic meta (still shows up!)
        pages.append({'path': path, 'title': path, 'desc': '', 'tag': 'New', 'color': '#3fb950'})

for page in pages:
    page['category'] = CATEGORIES.get(page['path'], 'Other')
    page['featured'] = page['path'] in FEATURED
    if page['path'] in ALIASES:
        page['aliases'] = ALIASES[page['path']]

manifest = {'generated': datetime.date.today().isoformat(), 'pages': pages}
with open('manifest.json', 'w') as output:
    json.dump(manifest, output, ensure_ascii=False, indent=1)
    output.write('\n')
print(f'manifest.json: {len(pages)} pages')
PYEOF

git add -- manifest.json
if [ "$#" -gt 0 ]; then git add -- "$@"; fi
git diff --cached --quiet && echo "Nothing staged. Pass explicit paths to publish edited files." && exit 0
git commit -m "$message" --quiet
git push --quiet
echo "pushed ✅ → https://peteragility.github.io/demo/"
