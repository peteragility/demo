# AWS re:Invent 2026 for Databricks

A static briefing page: the re:Invent 2026 data and analytics announcements that touch Databricks, each with its launch status, the Databricks surface it overlaps, and a suggested way to talk about it. Published at https://peteragility.github.io/demo/aws-reinvent-2026/.

## Maintain

- Content lives directly in `index.html`: one `<article class="card" data-theme="…">` per announcement, plus the "At a glance" table. Keep both in step.
- Status pills: `pill-ga` for GA or launched, `pill-prev` for public preview / preview, `pill-dev` for in development. Update the pill, the date line, the glance table and the "Compiled" date in the header, description meta and footer when a status changes.
- Every card ends with a `Sources` line of links. Add a claim only with a source; label vendor performance numbers as the vendor's own.
- The filter buttons are progressive enhancement. Without JavaScript all cards are visible.
- Lakebase claims should match `../lakebase-content/facts.json` (branches, analytics sync). If those facts change, update the "Why it matters" text here.
- Themes: `lakebase`, `lakehouse`, `catalog`, `governance`, `models`. Each needs a matching filter button in `.filters`.
- Unity Gateway claims come from the docs pages (`ai-gateway/`, `ai-gateway/budgets`, `ai-gateway/rate-limits`, `ai-gateway/coding-agent-model-selection`). Smart Routing is Beta; re-check its supported agents before quoting.

## Validate and publish

```sh
node scripts/check-site.mjs
node --test tests/*.test.cjs
./demo-push.sh "AWS re:Invent 2026 briefing for Databricks: add Bedrock Gateway, Ergo and agent launches" aws-reinvent-2026/index.html aws-reinvent-2026/README.md
```

`aws-reinvent-2026/` is listed in the `META` and `CATEGORIES` maps in `demo-push.sh` so the homepage card gets a real title and description.
