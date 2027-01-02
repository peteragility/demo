# el-nino-mechanism

聖嬰現象（El Niño）六步機制互動剖面圖：信風、暖水庫、凱爾文波、正回饋、全球效應、反聖嬰鐘擺。單頁 SVG 動畫＋自動播放／逐步導航，繁體廣東話。

- Live: https://peteragility.github.io/demo/el-nino-mechanism/
- Source: `index.html`（self-contained；單一 inline script，progressive enhancement 無依賴）
- Revalidate: `node scripts/check-site.mjs` + `node --test tests/` + browser probe at 320/390/1440px（scrollWidth ≤ innerWidth、無 console error、六個步驟按鈕各點一次）
