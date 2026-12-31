#!/usr/bin/env python3
"""Build ../v2-data.json from the declarative catalog.json plus auto-refreshed regions and proven rates.

catalog.json is the single reviewed source of truth for all models, rates, tiers, notes, insights
and sources. This script applies only deterministic derived layers on top of it:
- proven single-rate / newly priced Databricks edits from prices-auto.json;
- Databricks AWS / Azure / GCP regions and Bedrock card-derived regions from endpoints-auto.json;
- Databricks +10% regional-processing Priority tiers and Unity Gateway service-name ordering;
- invariant checks (Anthropic cache-hit share, variant IDs, lifecycle notices).
"""
import argparse
import copy
import datetime as dt
import hashlib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
REVIEWED = "2026-10-09"
RATE_FIELDS = ("in", "out", "cache_read", "cache_write", "cache_write_1h", "cache_storage", "cache_write_12h")
PLATFORMS = ("databricks", "official", "bedrock", "azure_foundry", "fireworks", "gcloud", "alicloud")
# Share of the same tier's input price that Anthropic charges for a cache hit:
# 2.5% on Fable 5.1 / 5.2, 5% on Opus 5.5 / 5.6 and Sonnet 5.5 / 5.6, 10% on every other Claude model.
CACHE_HIT = {
    "anthropic/claude-fable-5.2": 0.025,
    "anthropic/claude-fable-5.1": 0.025,
    "anthropic/claude-opus-5.5": 0.05,
    "anthropic/claude-sonnet-5.5": 0.05,
    "anthropic/claude-opus-5.6": 0.05,
    "anthropic/claude-sonnet-5.6": 0.05,
}
FIELD_NAMES = {
    "in": "input",
    "out": "output",
    "cache_read": "cache read",
    "cache_write": "cache write",
    "cache_write_1h": "1-hour cache write",
    "cache_write_12h": "12-hour cache write",
}


def rates(i, o, cr=None, cw=None, cw1h=None, storage=None):
    return {k: v for k, v in zip(RATE_FIELDS, (i, o, cr, cw, cw1h, storage)) if v is not None}


def offer(i, o, cr=None, cw=None, cw1h=None, *, src, tier, model_id=None,
          regions=None, note=None, storage=None, scope="global", **extra):
    return dict(rates(i, o, cr, cw, cw1h, storage), src=src, tier=tier,
                model_id=model_id, regions=regions, note=note, status="priced",
                pricing_checked_at=REVIEWED, availability_checked_at=REVIEWED,
                comparison_scope=scope, service_tier="standard", model_match="confirmed", **extra)


def variant(label, i, o, cr=None, cw=None, cw1h=None, *, scope="global", service="standard", **extra):
    return dict(rates(i, o, cr, cw, cw1h), label=label, comparison_scope=scope, service_tier=service, **extra)


def make_variant(v, day):
    v = dict(v)
    price_day = v.pop("pricing_checked_at", day)
    out = variant(v.pop("label"), v.pop("in"), v.pop("out"), v.pop("cache_read", None), v.pop("cache_write", None), v.pop("cache_write_1h", None),
                  scope=v.pop("scope", "global"), service=v.pop("service", "standard"), **v)
    out["pricing_checked_at"] = price_day
    return out


def M_valid(v):
    return isinstance(v, (int, float)) and v >= 0


def shift(day, delta):
    return (dt.date.fromisoformat(day) + dt.timedelta(days=delta)).isoformat()


def pretty(day):
    d = dt.date.fromisoformat(day)
    return f"{d.day} {d.strftime('%b %Y')}"


def find_offer(cell, path):
    """(offer that carries the date, rates dict) for a prices-auto.json path: "base", "variant:<label>",
    either followed by "/long_context"."""
    long_context = path.endswith("/long_context")
    head = path.removesuffix("/long_context") if long_context else path
    if head == "base":
        target = cell
    else:
        target = next((v for v in cell.get("variants", []) if "variant:" + v.get("label", "") == head), None)
    if target is None:
        return None, None
    r = target.get("long_context") if long_context else target
    return (target, r) if isinstance(r, dict) else (None, None)


def apply_proven(cell, edits, name, platform, regional_uplift=False):
    """Applies the rates the daily check proved (prices-auto.json) to one offer; returns change-log lines.
    With regional_uplift (Databricks), a regional (⌖) tier that mirrors the edited rate at +10% follows it."""
    log = []
    for e in edits:
        target, r = find_offer(cell, e["offer"])
        if r is None or r.get(e["field"]) is None or abs(r[e["field"]] - e["new"]) < 1e-9:
            continue  # the tier is gone, or the reviewed data already has the new rate
        if abs(r[e["field"]] - e["old"]) > 1e-9:
            continue  # the reviewed data has moved on since the check
        r[e["field"]] = e["new"]
        target["pricing_checked_at"] = e["date"]
        if regional_uplift:
            for v in cell.get("variants", []):
                if v.get("comparison_scope") != "regional" or v.get("service_tier") != target.get("service_tier", "standard"):
                    continue
                twin = v.get("long_context") if e["offer"].endswith("/long_context") else v
                if isinstance(twin, dict) and twin.get(e["field"]) is not None and abs(twin[e["field"]] - round(e["old"] * 1.1, 6)) < 1e-6:
                    twin[e["field"]] = round(e["new"] * 1.1, 6)
                    v["pricing_checked_at"] = e["date"]
        tier = "" if e["offer"] == "base" else " (" + e["offer"].replace("variant:", "").replace("/long_context", ", long context") + ")"
        usd = lambda v: f"${v:.2f}" if round(v, 2) == v else f"${v:g}"
        log.append(f"{e['date']}: {name} on {platform}{tier}: {FIELD_NAMES.get(e['field'], e['field'])} {usd(e['old'])} → {usd(e['new'])}, "
                   f"applied by the daily check from its official source.")
    return log


def new_offer(cell, e, name, source_meta):
    """A Databricks offer that its DBU tables now price (prices-auto.json offer "new"): the listed rates and its
    Priority tier; for a ⌖ model, dbx_endpoints derives the +10% regional tiers."""
    r, src = e["rates"], cell.get("src") or "dbx_prop"
    # Keep a reviewed endpoint or Unity Gateway service name; the catalog slug is only a fallback.
    model_id = cell.get("model_id") or e.get("model_id")
    curated_notes = cell.get("curated_notes")
    post_notes = cell.get("post_notes")
    curated_cw = cell.get("curated_cache_write")
    gw_id = cell.get("gateway_only_id")
    cell.clear()
    cell.update(offer(r["in"], r["out"], r.get("cache_read"), r.get("cache_write"), r.get("cache_write_1h"), src=src, tier="Standard pay-per-token",
                      model_id=model_id, model_id_source="dbx_models", dbu_rate_basis=0.07))
    cell.update(pricing_checked_at=e["date"], availability_checked_at=e["date"], model_id_checked_at=e["date"], url=source_meta.get(src, {}).get("url"))
    if curated_notes:
        cell["curated_notes"] = curated_notes
    if post_notes:
        cell["post_notes"] = post_notes
    if curated_cw:
        cell["curated_cache_write"] = curated_cw
    if gw_id:
        cell["gateway_only_id"] = gw_id
    variants = []
    if e.get("priority"):
        p = e["priority"]
        variants.append(variant("Priority", p["in"], p["out"], p.get("cache_read"), p.get("cache_write"), p.get("cache_write_1h"), service="priority"))
    if e.get("regional"):
        variants.append(dict(label="Regional processing ⌖ +10%", comparison_scope="regional", service_tier="standard"))
    for v in variants:
        v["pricing_checked_at"] = e["date"]
    if variants:
        cell["variants"] = variants
    return f"{e['date']}: Databricks now prices {name} at ${r['in']:g} / ${r['out']:g} per its DBU table, added by the daily check."


def dbx_endpoints(cell, found):
    """Build Databricks regions, notes, IDs and +10% regional Priority tiers from endpoints-auto.json."""
    curated_notes = cell.pop("curated_notes", [])
    post_notes = cell.pop("post_notes", [])
    curated_cw = cell.pop("curated_cache_write", None)
    gw_id = cell.pop("gateway_only_id", None)
    if cell["status"] == "priced":
        variants = cell.setdefault("variants", [])
        cell["endpoint"] = "Default"
        regional = [v for v in variants if v.get("comparison_scope") == "regional"]
        priority = [v for v in variants if v.get("service_tier") == "priority" and v.get("comparison_scope") != "regional"]
        uplift = lambda o: {f: round(o[f] * 1.1, 6) for f in RATE_FIELDS if f in o}
        for v in regional:
            if v.get("service_tier") != "standard":
                continue
            for field, value in uplift(cell).items():
                if field not in v:
                    v[field] = value
                elif abs(v[field] - value) > 1e-6 and not v.get("promotion"):
                    raise ValueError(f"{cell.get('model_id')}: regional {field} {v[field]} is not +10% of {cell[field]}")
            if cell.get("long_context") and not v.get("long_context"):
                v["long_context"] = uplift(cell["long_context"])
        if regional and priority and not any(v.get("service_tier") == "priority" for v in regional):
            p = priority[0]
            up = uplift(p)
            if p.get("long_context"):
                up["long_context"] = uplift(p["long_context"])
            extra = {}
            if p.get("promotion"):
                after = uplift(p["promotion"]["after"])
                if p["promotion"]["after"].get("long_context"):
                    after["long_context"] = uplift(p["promotion"]["after"]["long_context"])
                extra["promotion"] = dict(p["promotion"], after=dict(after, tier="Regional processing ⌖ Priority"))
            if p.get("valid_through"):
                extra["valid_through"] = p["valid_through"]
            variants.append(dict(up, label="Regional processing ⌖ Priority", comparison_scope="regional", service_tier="priority",
                                 pricing_checked_at=p["pricing_checked_at"], derived="Priority × 1.1 (Databricks regional-processing uplift)", **extra))
        for v in variants:
            # A reviewed endpoint label (a separate Fast endpoint, say) is kept.
            v.setdefault("endpoint", "Regional processing ⌖" if v.get("comparison_scope") == "regional" else "Default")
        if not variants:
            del cell["variants"]
    regions = (found or {}).get("regions", [])
    notes = []
    if any(r[1] == "global" for r in regions):
        notes.append(["Residency", "Cross-geo regions need cross-geography routing enabled; Databricks serves them based on GPU availability."])
    if any(v.get("comparison_scope") == "regional" for v in cell.get("variants", [])):
        notes.append(["Regional processing", "With regional processing (data residency) enabled, ⌖ models are charged 10% more."])
    if found and found.get("adi"):
        notes.append(["Azure", "Azure Databricks provides access through ADI Services, provided by Databricks (†)."])
    if not found:
        notes.append(["Regions", "The endpoint is in the supported-models catalog but not yet in Databricks' region tables."])
    if cell["status"] == "priced":  # an offered model with no published DBU price has no DBU billing line
        notes.append(["Billing", "DBU list rate $0.07 per DBU; committed-use discounts lower it."])
    if cell["status"] == "priced":
        policy = "priced" if M_valid(cell.get("cache_write")) else "input-rate" if M_valid(cell.get("cache_read")) else "no-caching"
    else:
        policy = "not-listed"
    ids = [cell["model_id"]] if cell.get("model_id") else []
    if gw_id:
        ids = [gw_id + " (Unity Gateway model service name; use it in requests)",
               *[i + " (catalog endpoint; direct queries are not supported)" if i == cell.get("model_id") else i for i in ids]]
    cell.pop("regions", None)
    cell["endpoints"] = dict(
        checked_at=(found or {}).get("changed_at") or REVIEWED,
        src=["dbx_region", "dbx_region_azure", "dbx_region_gcp"],
        regions=regions or [],
        hk=(found or {}).get("hk") or ["unknown", "Not in Databricks' region tables yet"],
        tw=(found or {}).get("tw") or ["unknown", "Not in Databricks' region tables yet"],
        notes=curated_notes + notes + post_notes,
        ids=ids,
        cache_write=curated_cw or policy,
    )


def finish_variants(data):
    """Ensure every variant has a stable ID and required defaults."""
    for m in data["models"].values():
        for c in m["platforms"].values():
            used = {v["id"] for v in c.get("variants", []) if v.get("id")}
            for n, v in enumerate(c.get("variants", [])):
                if not v.get("id"):
                    k = n
                    while "variant-" + str(k) in used:
                        k += 1
                    v["id"] = "variant-" + str(k)
                    used.add(v["id"])
                v.setdefault("model_match", c.get("model_match", "confirmed"))
                v.setdefault("pricing_checked_at", c.get("pricing_checked_at"))
                if c.get("promotion") and not (v.get("promotion") or v.get("valid_through") or v.get("future_only") or v.get("context_only")):
                    v["valid_through"] = c["promotion"]["ends_on"]
                v.setdefault("comparison_scope", c.get("comparison_scope", "global"))
                v.setdefault("service_tier", "standard")


def check_cache_reads(data):
    """Every Claude tier outside Databricks that lists a cache read charges the model's CACHE_HIT share
    of its own input rate, so a tier edited by hand cannot drift from its model's rule."""
    for key, m in data["models"].items():
        if not key.startswith("anthropic/"):
            continue
        share = CACHE_HIT.get(key, 0.1)
        for pl, c in m["platforms"].items():
            if pl == "databricks" or c.get("status") != "priced":
                continue
            for o in [c, *c.get("variants", []), c.get("long_context") or {}, (c.get("promotion") or {}).get("after") or {}]:
                if o.get("in") is None or o.get("cache_read") is None:
                    continue
                want = o["in"] * share
                if abs(o["cache_read"] - want) > max(1e-6, want * 0.01):
                    raise ValueError(f"{m['name']} · {pl} · {o.get('label') or c.get('tier')}: cache read {o['cache_read']} "
                                     f"is not {share:g} x its input {o['in']} ({round(want, 6)}).")


def lifecycle_notices(data):
    """Model warnings expire with the date they describe; retirement warnings switch to past tense."""
    for key, m in data["models"].items():
        warn = m.pop("warn", None)
        if not warn:
            continue
        dbx = m["platforms"]["databricks"]
        if dbx.get("retires_on"):
            day = dbx["retires_on"]
            m["notices"] = [dict(text=warn, until=shift(day, -1)),
                            {"text": "Retired on Databricks " + pretty(day) + " · use " + " or ".join(dbx["replacement"]), "from": day}]
            continue
        ends = [o["promotion"]["ends_on"] for c in m["platforms"].values() for o in [c, *c.get("variants", [])] if o.get("promotion")]
        if not ends:
            raise ValueError("Warning without a dated event for " + key)
        m["notices"] = [dict(text=warn, until=min(ends))]


def build():
    catalog = json.loads((HERE / "catalog.json").read_text())
    auto = json.loads((HERE / "endpoints-auto.json").read_text())
    proven = json.loads((HERE / "prices-auto.json").read_text()).get("changes", [])

    data = {
        "schema": catalog["schema"],
        "usd_per_dbu": catalog["usd_per_dbu"],
        "basis": catalog["basis"],
        "sources": sorted({s["url"] for s in catalog["source_meta"].values()}),
        "source_meta": copy.deepcopy(catalog["source_meta"]),
        "platform_meta": copy.deepcopy(catalog["platform_meta"]),
        "groups": copy.deepcopy(catalog["groups"]),
        "insights": copy.deepcopy(catalog["insights"]),
        "models": copy.deepcopy(catalog["models"]),
        "reviewed_at": catalog["reviewed_at"],
        "changes": list(catalog["changes"]),
    }

    proven_log = []
    for key, model in data["models"].items():
        model["model_key"] = key
        for pl, cell in model["platforms"].items():
            regions_from_card = cell.pop("regions_from_card", False)
            if pl == "bedrock" and regions_from_card and key in auto.get("bedrock", {}) and cell.get("endpoints"):
                card = auto["bedrock"][key]
                cell["endpoints"].update(
                    regions=card["regions"],
                    hk=card["hk"],
                    tw=card["tw"],
                    checked_at=max(cell["endpoints"]["checked_at"], card.get("changed_at", "")),
                )
            mine = [e for e in proven if e["model"] == key and e["platform"] == pl]
            news = [e for e in mine if e["offer"] == "new"]
            if news and cell.get("status") != "priced":
                proven_log.append(new_offer(cell, news[-1], model.get("name", key), data["source_meta"]))
            mine = [e for e in mine if e["offer"] != "new"]
            if mine and cell.get("status") == "priced":
                label = data.get("platform_meta", {}).get(pl, {}).get("label", pl)
                proven_log += apply_proven(cell, mine, model.get("name", key), label, regional_uplift=pl == "databricks")
            if pl == "databricks" and cell["status"] in ("priced", "unverified"):
                dbx_endpoints(cell, auto["databricks"].get(key))
            cell.setdefault("model_id", None)
            cell.setdefault("pricing_checked_at", None)
            cell.setdefault("availability_checked_at", REVIEWED)
            cell["url"] = cell.get("url") or data["source_meta"].get(cell.get("src"), {}).get("url")
            if cell.get("model_id") and not cell.get("model_id_checked_at"):
                cell["model_id_checked_at"] = REVIEWED
            if cell["status"] == "priced" and not cell["url"]:
                raise ValueError("Missing source for " + key + " / " + pl)

    finish_variants(data)
    check_cache_reads(data)
    lifecycle_notices(data)

    if proven_log:
        data["reviewed_at"] = max(data["reviewed_at"], max(line[:10] for line in proven_log))
        data["changes"] = proven_log[::-1] + data["changes"]
    return data


ASSETS = ("v2.css", "v2-math.js", "v2-app.js")


def asset_versions(html):
    """index.html with each asset's ?v= set to the first 12 hex digits of its SHA-256, so a changed script or
    stylesheet is never served from a visitor's cache under the old URL."""
    for name in ASSETS:
        digest = hashlib.sha256((HERE.parent / name).read_bytes()).hexdigest()[:12]
        html = re.sub(re.escape(name) + r"\?v=[0-9a-f]+", f"{name}?v={digest}", html)
    return html


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Exit nonzero if v2-data.json or the asset versions in index.html are out of date.")
    args = parser.parse_args()
    out = HERE.parent / "v2-data.json"
    page = HERE.parent / "index.html"
    built = json.dumps(build(), ensure_ascii=False, indent=1) + "\n"
    # A bare copy of v2-maintenance (the source-review tests build one) has no page to version.
    has_page = page.exists() and all((HERE.parent / name).exists() for name in ASSETS)
    html = page.read_text() if has_page else ""
    if args.check:
        if not out.exists() or out.read_text() != built:
            raise SystemExit("v2-data.json is out of date; run python v2-maintenance/build-data.py")
        if has_page and asset_versions(html) != html:
            raise SystemExit("index.html asset versions are out of date; run python v2-maintenance/build-data.py")
        print("v2-data.json matches the reviewed source.")
        return
    out.write_text(built)
    if has_page and asset_versions(html) != html:
        page.write_text(asset_versions(html))
        print("Updated asset versions in index.html.")
    models = json.loads(built)["models"]
    priced = sum(c["status"] == "priced" for m in models.values() for c in m["platforms"].values())
    print(f"Wrote {out.name}: {len(models)} models, {priced} priced offers.")


if __name__ == "__main__":
    main()
