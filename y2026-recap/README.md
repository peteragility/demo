# 2026 年度回顧

`index.html` — 全球科技、國際、香港新聞各 Top 10（截至 2026-12-24），逐條附日期、摘要、來源連結、信度標記。

重驗方式：
- 內容：逐條開來源連結，對照日期同數字；科技榜以官方新聞稿（NVIDIA IR、SpaceX IR、OpenAI、Gartner）爲先。
- 結構：`node scripts/check-site.mjs`、`node --test tests/`。
- 手機：320 / 390 / 1440 px 檢查 `scrollWidth > innerWidth`。
