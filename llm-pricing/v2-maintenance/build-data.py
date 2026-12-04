#!/usr/bin/env python3
"""Build the page dataset; writes only ../v2-data.json.

The seed preserves the 2026-09-28 reviewed offers. Corrections below reference
the official documents reviewed on 2026-10-02. Dates belong to individual offers;
unverified prices and endpoint IDs stay empty. All rates are USD / million tokens.
"""
import argparse
import copy
import datetime as dt
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REVIEWED = "2026-10-09"
RATE_FIELDS = ("in", "out", "cache_read", "cache_write", "cache_write_1h", "cache_storage", "cache_write_12h")
PLATFORMS = ("databricks", "official", "bedrock", "azure_foundry", "fireworks", "gcloud", "alicloud")
# Share of the same tier's input price that Anthropic charges for a cache hit (pricing page, 2026-10-08):
# 2.5% on Fable 5.1, 5% on Opus 5.5 and Sonnet 5.5, 10% on every other Claude model. Databricks bills
# Claude from its own DBU tables (still 10% for Sonnet 5.5), which review-sources.py checks number by number.
CACHE_HIT = {"anthropic/claude-fable-5.2": 0.025, "anthropic/claude-fable-5.1": 0.025,
             "anthropic/claude-opus-5.5": 0.05, "anthropic/claude-sonnet-5.5": 0.05}


def rates(i, o, cr=None, cw=None, cw1h=None, storage=None):
    return {k: v for k, v in zip(RATE_FIELDS, (i, o, cr, cw, cw1h, storage)) if v is not None}


def offer(i, o, cr=None, cw=None, cw1h=None, *, src, tier, model_id=None,
          regions=None, note=None, storage=None, scope="global", **extra):
    return dict(rates(i, o, cr, cw, cw1h, storage), src=src, tier=tier,
                model_id=model_id, regions=regions, note=note, status="priced",
                pricing_checked_at=REVIEWED, availability_checked_at=REVIEWED,
                comparison_scope=scope, service_tier="standard", model_match="confirmed", **extra)


def pending(note, src, model_id=None, available=None):
    return dict(status="unverified", note=note, src=src, model_id=model_id,
                available=available, pricing_checked_at=None, availability_checked_at=REVIEWED)


def unavailable(src, note=None):
    return dict(status="unavailable", src=src, note=note,
                pricing_checked_at=None, availability_checked_at=REVIEWED)


def variant(label, i, o, cr=None, cw=None, cw1h=None, *, scope="global", service="standard", **extra):
    return dict(rates(i, o, cr, cw, cw1h), label=label, comparison_scope=scope,
                service_tier=service, pricing_checked_at=REVIEWED, **extra)


def promo(cell, ends, after, label, tier):
    # The tier label the offer carries once the promotion has ended.
    cell["promotion"] = dict(ends_on=ends, after=dict(after, tier=tier), label=label)


def shift(day, days):
    return (dt.date.fromisoformat(day) + dt.timedelta(days=days)).isoformat()


def pretty(day):
    d = dt.date.fromisoformat(day)
    return f"{d.day} {d:%b %Y}"


def normalize(data):
    ids = set(json.loads((HERE / "verified-ids.json").read_text())["databricks"])
    exceptions = {
        "qwen/qwen3.5-122b": "databricks-qwen35-122b-a10b",
        "qwen/qwen3-next-80b-instruct": "databricks-qwen3-next-80b-a3b-instruct",
        "deepseek/deepseek-v4-pro": "databricks-deepseek-v4-pro-0813",
        "deepseek/deepseek-v4-flash": "databricks-deepseek-v4-flash-0731",
        "meta/llama-3.3-70b": "databricks-meta-llama-3-3-70b-instruct",
        "meta/llama-3.1-8b": "databricks-meta-llama-3-1-8b-instruct",
        "moonshot/kimi-k2.7": None,  # Absent from the current catalog; no inferred endpoint ID.
    }
    for key, model in data["models"].items():
        model.pop("verified", None)  # A model-wide flag would hide offer-level uncertainty.
        model["model_key"] = key
        for pl in PLATFORMS:
            c = model["platforms"].setdefault(pl, {"unknown": True})
            old_status = "unverified" if c.get("unknown") else "unavailable" if c.get("not_offered") else "priced"
            c.setdefault("status", old_status)
            c.pop("unknown", None)
            c.pop("not_offered", None)
            c.setdefault("model_id", None)
            c.setdefault("model_match", "confirmed" if c["status"] == "priced" else "unverified")
            c.setdefault("comparison_scope", "global")
            c.setdefault("service_tier", "standard")
            c.setdefault("pricing_checked_at", "2026-09-28" if c["status"] == "priced" else None)
            c.setdefault("availability_checked_at", "2026-09-28")
            if pl == "databricks":
                candidate = exceptions.get(key, "databricks-" + key.split("/", 1)[1].replace(".", "-"))
                if candidate in ids:
                    c["model_id"] = candidate
                    c["model_id_source"] = "dbx_models"
                    c["model_id_checked_at"] = REVIEWED
                if c["status"] == "priced":
                    c["pricing_checked_at"] = REVIEWED
                    c["dbu_rate_basis"] = data["usd_per_dbu"]
                # Processing scope is descriptive only; price comparisons use each platform's cheapest
                # standard price in any region. US-hosted endpoints are regional, like Bedrock us-east-1.
                if (c.get("regions") or "").startswith("US only"):
                    c["comparison_scope"] = "regional"
            if pl == "official" and model["group"] == "openai":
                c["model_id"] = key.split("/", 1)[1]
                c["model_id_source"] = "openai"
                c["model_id_checked_at"] = REVIEWED
            if pl == "official" and key == "deepseek/deepseek-v4-pro":
                c["model_id"] = "deepseek-v4-pro"
                c["snapshot"] = "DeepSeek-V4-Pro-0813"
                c["model_id_source"] = "deepseek"
                c["model_id_checked_at"] = REVIEWED
            if pl == "official" and key == "deepseek/deepseek-v4.1-flash":
                c["model_id"] = "deepseek-flash"
                c["snapshot"] = "DeepSeek-V4.1-Flash-1017"
                c["model_id_source"] = "deepseek"
                c["model_id_checked_at"] = "2026-10-18"
            if pl == "official" and key in ("moonshot/kimi-k3", "moonshot/kimi-k2.7"):
                c["model_id"] = "kimi-k3" if key.endswith("k3") else "kimi-k2.7-code"
                c["model_id_source"] = "moonshot"
                c["model_id_checked_at"] = REVIEWED
            if pl in ("official", "gcloud") and model["group"] == "google":
                c["model_id"] = key.split("/", 1)[1]
                c["model_id_source"] = "google" if pl == "official" else "vertex"
                c["model_id_checked_at"] = REVIEWED
            if pl == "bedrock" and model["group"] == "openai" and c["status"] == "priced":
                c["model_id"] = "openai." + key.split("/", 1)[1]
                c["model_id_source"] = "aws_openai"
                c["model_id_checked_at"] = REVIEWED
            tier = c.get("tier", "")
            if pl == "gcloud" and tier == "Vertex MaaS":
                c["comparison_scope"] = "unverified"
                c["comparison_note"] = "Price is verified; this MaaS offer's processing scope is not confirmed."
            if "Data Zone" in tier:
                c["comparison_scope"] = "data-zone"
            elif "In-region only" in tier or "On-demand (us-east-1)" in tier:
                c["comparison_scope"] = "regional"
            if pl == "fireworks" and "dedicated GPU" in c.get("note", ""):
                c["status"] = "dedicated"
                c["availability_checked_at"] = REVIEWED
            for n, v in enumerate(c.get("variants", [])):
                label = v["label"]
                v["id"] = "variant-" + str(n)
                v.setdefault("pricing_checked_at", c["pricing_checked_at"])
                v.setdefault("comparison_scope", c["comparison_scope"])
                v.setdefault("service_tier", "standard")
                if any(s in label.lower() for s in ("regional", "in-region", "us-only", "us geo", "tokyo")):
                    v["comparison_scope"] = "regional"
                if "Data Zone" in label or "Data Zone" in tier:
                    v["comparison_scope"] = "data-zone"
                if "Priority" in label or "Fast mode" in label or label == "Fast":
                    v["service_tier"] = "priority"
                elif "Flex" in label:
                    v["service_tier"] = "flex"
                elif "Batch" in label:
                    v["service_tier"] = "batch"
                elif "off-peak" in label.lower() or "idle hours" in label.lower():
                    # Time-of-day discounts are listed but not compared: the listed peak rate always applies.
                    v["service_tier"] = "off-peak"
                # Historical alternate snapshots are not substitutes for the row's model.
                if any(s in label for s in ("“V4 Flash” SKU", "deepseek-v4-flash SKU")):
                    v["model_match"] = "unverified"
                    v["comparison_note"] = "A different snapshot; excluded from same-model comparisons."


def add_models(data):
    models = data["models"]
    sonnet = copy.deepcopy(models["anthropic/claude-sonnet-5"])
    sonnet.update(name="Claude Sonnet 5.5", short="Sonnet 5.5", model_key="anthropic/claude-sonnet-5.5", cache_read=0.1,
                  badges=["Added"], ctx="1M", note="Current Sonnet generation; verified on all five priced platforms.")
    for pl in PLATFORMS:
        c = sonnet["platforms"][pl]
        c["availability_checked_at"] = REVIEWED
        if c["status"] == "priced":
            c["pricing_checked_at"] = REVIEWED
            c["model_id"] = {"databricks": "databricks-claude-sonnet-5-5", "bedrock": "anthropic.claude-sonnet-5-5"}.get(pl, "claude-sonnet-5-5")
            c["model_id_source"] = "dbx_models" if pl == "databricks" else "anthropic_models"
            c["model_id_checked_at"] = REVIEWED
            c["regions"] = "Consult the current model-region catalog for this endpoint."
            for v in c.get("variants", []):
                v["pricing_checked_at"] = REVIEWED
                # Residency premiums include both cache-write TTLs.
                if v["comparison_scope"] == "regional":
                    v.update(cache_write=2.75, cache_write_1h=4.4)
    sonnet["platforms"]["official"]["variants"][0].update(cache_write=1.25, cache_write_1h=2.0)
    # 2026-10-08: Anthropic cut the Sonnet 5.5 cache hit to 5% of input (was 10%). Each tier's cache
    # read follows its own input rate; Databricks' DBU tables still publish 10%.
    for pl in PLATFORMS:
        c = sonnet["platforms"][pl]
        if pl != "databricks" and c["status"] == "priced":
            for o in [c, *c.get("variants", [])]:
                if o.get("cache_read") is not None:
                    o["cache_read"] = round(o["in"] * CACHE_HIT["anthropic/claude-sonnet-5.5"], 6)
    models["anthropic/claude-sonnet-5.5"] = sonnet

    # Claude Haiku 5.5 (reviewed 2026-10-08): Anthropic pricing page and the Bedrock
    # marketplace price list list it at 10% of the Haiku 4.5 rates; the cache-hit rate is
    # the new base 10% (no tiered cut for Haiku). 1M context is explicitly excluded.
    haiku = copy.deepcopy(models["anthropic/claude-haiku-4.5"])
    haiku.update(name="Claude Haiku 5.5", short="Haiku 5.5", model_key="anthropic/claude-haiku-5.5",
                 badges=["Added"], ctx="1M",
                 note="High-volume, latency-sensitive tier: one tenth of Haiku 4.5. Prompts over 100K tokens are billed at 5x every rate ($0.50 / $2.50).")
    for pl in PLATFORMS:
        c = haiku["platforms"][pl]
        c["availability_checked_at"] = REVIEWED
        if c["status"] == "priced":
            c["pricing_checked_at"] = REVIEWED
            c["model_id"] = {"databricks": "databricks-claude-haiku-5-5", "bedrock": "anthropic.claude-haiku-5-5"}.get(pl, "claude-haiku-5-5")
            c["model_id_source"] = "dbx_models" if pl == "databricks" else "anthropic_models"
            c["model_id_checked_at"] = REVIEWED
            c["regions"] = "Consult the current model-region catalog for this endpoint."
            for field in ("in", "out", "cache_read", "cache_write", "cache_write_1h"):
                if c.get(field) is not None:
                    c[field] = round(c[field] / 10, 6)
            for v in c.get("variants", []):
                v["pricing_checked_at"] = REVIEWED
                for field in ("in", "out", "cache_read", "cache_write", "cache_write_1h"):
                    if v.get(field) is not None:
                        v[field] = round(v[field] / 10, 6)
    # 2026-10-09: Databricks' proprietary DBU table lists Claude Haiku 5.5 ⌖ at the same one-tenth rates
    # (1.429 / 7.143 DBU = $0.10 / $0.50).
    dbx = haiku["platforms"]["databricks"]
    for each in [dbx, *dbx.get("variants", [])]:
        each["pricing_checked_at"] = "2026-10-09"
    dbx.update(availability_checked_at="2026-10-09", model_id_checked_at="2026-10-09")
    # Haiku 5.5 is priced by prompt length (1M context): over 100,000 prompt tokens every rate is 5x, as Anthropic,
    # Databricks (DBU long-context row), Bedrock and Vertex list (2026-10-09); regional tiers stay +10%, cache writes
    # included. US-only inference on the Claude API is 1.1x (Claude 4.6 and later).
    long = rates(0.5, 2.5, 0.05, 0.625, 1.0)
    up = lambda r: {k: round(x * 1.1, 6) for k, x in r.items()}
    for pl in ("official", "databricks", "bedrock", "gcloud"):
        c = haiku["platforms"][pl]
        c.update(context_threshold=100000, long_context=dict(long))
        for v in c.get("variants", []):
            if v.get("comparison_scope") == "regional":
                v.update(cache_write=0.1375, cache_write_1h=0.22)
                if pl != "databricks":  # Databricks derives its ⌖ long-context tier from the base
                    v["long_context"] = up(long)
    haiku["platforms"]["official"]["variants"].append(
        variant("US-only inference ×1.1", 0.11, 0.55, 0.011, 0.1375, 0.22, scope="regional", long_context=up(long)))
    haiku["platforms"]["azure_foundry"] = pending("Not in the reviewed Microsoft Foundry price list for current Claude models.", "azure_claude")
    models["anthropic/claude-haiku-5.5"] = haiku
    if "Replaced" not in models["anthropic/claude-haiku-4.5"].get("badges", []):
        models["anthropic/claude-haiku-4.5"]["badges"] = models["anthropic/claude-haiku-4.5"].get("badges", []) + ["Replaced"]

    common_closed = {
        "gcloud": unavailable("vertex", "Vertex offers gpt-oss; no closed OpenAI GPT offer was verified."),
        "fireworks": unavailable("fireworks_nexus", "Nexus routes with your own provider key; no Fireworks per-token offer."),
        "alicloud": unavailable("ali", "No closed OpenAI GPT offer in the reviewed Model Studio catalog."),
    }
    direct = offer(2, 10, 0.1, 2.5, src="openai", tier="Standard · ≤272K input", model_id="gpt-6.1-sol",
                   context_threshold=272000, long_context=rates(4, 15, 0.2, 5), cache_storage=0)
    direct["variants"] = [
        variant("Fast mode", 4, 20, 0.2, 5, service="priority", long_context=rates(8, 30, 0.4, 10), cache_storage=0),
        variant("Batch", 1, 5, 0.05, 1.25, service="batch", long_context=rates(2, 7.5, 0.1, 2.5), cache_storage=0),
        variant("Flex", 1, 5, 0.05, 1.25, service="flex", long_context=rates(2, 7.5, 0.1, 2.5), cache_storage=0),
        variant("Regional processing +10%", 2.2, 11, 0.11, 2.75, scope="regional", long_context=rates(4.4, 16.5, 0.22, 5.5), cache_storage=0),
    ]
    aws = offer(2, 10, 0.1, 2.5, src="aws_gpt61", tier="Global cross-region · runtime",
                model_id="openai.gpt-6.1-sol", context_threshold=272000, long_context=rates(4, 15, 0.2, 5),
                regions="Mantle in us-east-1; runtime US geographic / global cross-region profiles.",
                note="Implicit and explicit prompt caching supported (explicit: Responses, Chat Completions and InvokeModel; not Converse). Cache write billed at 1.25x, cache read at 0.05x of the input rate.", cache_storage=0)
    aws["variants"] = [variant("Mantle in-region (us-east-1)", 2.2, 11, 0.11, 2.75, scope="regional",
                               long_context=rates(4.4, 16.5, 0.22, 5.5), cache_storage=0),
                       variant("US geographic cross-region", 2.2, 11, 0.11, 2.75, scope="regional",
                               long_context=rates(4.4, 16.5, 0.22, 5.5), cache_storage=0)]
    models["openai/gpt-6.1-sol"] = dict(name="GPT-6.1 Sol", short="GPT-6.1 Sol", maker="OpenAI", group="openai", oss=False,
        ctx="1.05M", badges=["Added"], about="Agentic coding and reasoning", note="Databricks lists the endpoint; its price page still names GPT-6 Sol. No predecessor price is assumed.",
        platforms=dict(common_closed, databricks=pending("Supported pay-per-token endpoint; exact GPT-6.1 pricing is pending verification.", "dbx_models", "databricks-gpt-6-1-sol", True),
            official=direct, bedrock=aws, azure_foundry=pending("No exact GPT-6.1 Sol offer verified in the reviewed Azure retail catalog.", "azure")))
    dbx61 = offer(2, 10, 0.1, 2.5, src="dbx_prop", tier="Standard · short context", model_id="databricks-gpt-6-1-sol", model_id_source="dbx_models",
                  dbu_rate_basis=0.07, context_threshold=272000, long_context=rates(4, 15, 0.2, 5))
    dbx61["variants"] = [variant("Priority", 4, 20, 0.2, 5, service="priority", long_context=rates(8, 30, 0.4, 10)),
                         variant("Regional processing ⌖ +10%", 2.2, 11, 0.11, 2.75, scope="regional")]
    models["openai/gpt-6.1-sol"]["platforms"]["databricks"] = checked(dbx61, DBX_PRICED)

    for version, i, o, cr in [("3.5", 0.3, 2.5, 0.03), ("3.1", 0.25, 1.5, 0.025)]:
        key = "google/gemini-" + version + "-flash-lite"
        api_id = key.split("/", 1)[1]
        dbx = offer(i, o, cr, src="dbx_prop", tier="Standard · 20% promotion", model_id="databricks-" + api_id.replace(".", "-"),
                    regions="Global endpoint; cross-geography routing is required.", dbu_rate_basis=0.07)
        promo(dbx, "2027-01-31", rates(round(i / 0.8, 6), round(o / 0.8, 6), round(cr / 0.8, 6)), "Databricks 20% promotion", "Standard pay-per-token")
        pr = variant("Priority (promotion)", round(i * 1.8, 6), round(o * 1.8, 6), round(cr * 1.8, 6), service="priority")
        promo(pr, "2027-01-31", rates(round(i * 1.8 / 0.8, 6), round(o * 1.8 / 0.8, 6), round(cr * 1.8 / 0.8, 6)), "Databricks 20% promotion", "Priority")
        regional = variant("Regional processing +10%", round(i * 1.1, 6), round(o * 1.1, 6), round(cr * 1.1, 6), scope="regional")
        promo(regional, "2027-01-31", rates(round(i * 1.1 / 0.8, 6), round(o * 1.1 / 0.8, 6), round(cr * 1.1 / 0.8, 6)), "Databricks 20% promotion", "Regional processing +10%")
        dbx["variants"] = [pr, regional]
        off = offer(i, o, cr, src="google", tier="Gemini API paid tier · text", model_id=api_id, storage=1,
                    note="Cache storage: $1 / million token-hours. Audio input has a different price on 3.1 Flash-Lite.")
        # Google's published API rounds 3.5 Lite cache hits differently on Priority / Flex;
        # its Batch tier lists the exact half ($0.015) since the 2026-11-03 review.
        off["variants"] = [variant("Batch", i / 2, o / 2, 0.015 if version == "3.5" else cr / 2, service="batch", cache_storage=1 if version == "3.5" else 0.5),
                           variant("Flex", i / 2, o / 2, 0.02 if version == "3.5" else cr / 2, service="flex", cache_storage=1 if version == "3.5" else 0.5),
                           variant("Priority", round(i * 1.8, 6), round(o * 1.8, 6), 0.05 if version == "3.5" else round(cr * 1.8, 6), service="priority", cache_storage=1 if version == "3.5" else 1.8)]
        vertex = offer(i, o, cr, src="vertex", tier="Global endpoint · text", model_id=api_id, storage=1)
        vertex["variants"] = [variant("Priority", round(i * 1.8, 6), round(o * 1.8, 6), round(cr * 1.8, 6), service="priority"),
                              variant("Flex / Batch", i / 2, o / 2, cr / 2, service="flex"),
                              variant("Non-global +10%", round(i * 1.1, 6), round(o * 1.1, 6), round(cr * 1.1, 6), scope="regional")]
        models[key] = dict(name="Gemini " + version + " Flash-Lite", short=version + " Flash-Lite", maker="Google", group="google", oss=False,
            badges=["Added"], ctx=None, about="Text-token comparison; audio / generated images excluded",
            warn="Databricks 20% promotion through 31 Jan 2027", platforms=dict(databricks=dbx, official=off, gcloud=vertex,
                bedrock=unavailable("aws", "No Gemini offer in the reviewed Bedrock catalog."),
                azure_foundry=unavailable("azure", "No Gemini per-token offer verified on Foundry."),
                fireworks=unavailable("fireworks_nexus", "Fireworks Nexus does not offer a Gemini per-token API."),
                alicloud=unavailable("ali")))

    for version in ("4.7", "4.6"):
        key = "xai/grok-" + version
        dbx = offer(2, 6, 0.5, src="dbx_prop", tier="Standard · 20% promotion", model_id="databricks-grok-" + version.replace(".", "-"), dbu_rate_basis=0.07,
                    regions="Consult the current model-region catalog.")
        promo(dbx, "2027-01-31", rates(2.5, 7.5, 0.625), "Databricks 20% promotion", "Standard pay-per-token")
        regional = variant("Regional processing +10%", 2.2, 6.6, 0.55, scope="regional")
        promo(regional, "2027-01-31", rates(2.75, 8.25, 0.6875), "Databricks 20% promotion", "Regional processing +10%")
        dbx["variants"] = [regional]
        if version == "4.7":
            dbx = checked(dbx, DBX_PRICED)
        off = offer(2, 6, 0.5, src="xai_" + version.replace(".", ""), tier="xAI API · <200K input", model_id="grok-" + version,
                    context_threshold=200000, context_threshold_inclusive=True, long_context=rates(4, 12, 1),
                    note="At 200K input tokens or above, higher-context rates apply to every token in the request.")
        aws = offer(2, 6, 0.5, src="aws", tier="Global cross-region · runtime", model_id="xai.grok-" + version,
                    model_id_source="aws_grok" + version.replace(".", ""),
                    billing_sku="xai.grok-" + version + "-mantle-*-global-standard",
                    regions="Runtime routing uses global.xai.grok-" + version + " (global) or us.xai.grok-" + version + " (US geographic). Consult the model card for region support.")
        aws["variants"] = [variant("Mantle in-region", 2.2, 6.6, 0.55, scope="regional"),
                           variant("US geographic cross-region", 2.2, 6.6, 0.55, scope="geographic"),
                           variant("Global Priority", 3.5, 10.5, 0.875, service="priority"),
                           variant("Global Flex", 1, 3, 0.25, service="flex")]
        if version == "4.7":
            aws.update(tier="Global cross-region · runtime", model_id="xai.grok-4.7", model_id_source="aws_grok47",
                       regions="Use the global.xai.grok-4.7 runtime inference ID for global routing; US geographic routing uses us.xai.grok-4.7.",
                       note="Billing SKU names contain mantle; the current model card documents bedrock-runtime programmatic access.")
            aws["variants"] = [variant("US geographic cross-region", 2.2, 6.6, 0.55, scope="geographic"),
                               variant("Global Priority", 3.5, 10.5, 0.875, service="priority"),
                               variant("Global Flex", 1, 3, 0.25, service="flex")]
        vertex = offer(2, 6, 0.5, src="vertex", tier="Vertex MaaS · ≤200K input", context_threshold=200000,
                       long_context=rates(4, 12, 1), model_id=None, scope="unverified",
                       comparison_note="Price is verified; endpoint scope is not confirmed for this offer.")
        azure = pending("Grok 4.7 is not in the reviewed East US retail price list; exact offer not verified.", "azure")
        if version == "4.6":
            azure = offer(2, 6, 0.5, src="azure", tier="Global Standard · ≤200K input", billing_sku="Azure Grok Models · 4.6 Inp/Outp/Cached Glbl",
                          context_threshold=200000, long_context=rates(4, 12, 1))
            azure["variants"] = [variant("Data Zone", 2.2, 6.6, 0.55, scope="data-zone", long_context=rates(4.4, 13.2, 1.1))]
        models[key] = dict(name="Grok " + version, short="Grok " + version, maker="xAI", group="xai", oss=False, ctx="500K", badges=["Added"],
            warn="Databricks " + version + " promotion through 31 Jan 2027",
            platforms=dict(databricks=dbx, official=off, bedrock=aws, azure_foundry=azure, gcloud=vertex,
                           fireworks=unavailable("fireworks_models", "No Fireworks per-token offer verified."),
                           alicloud=unavailable("ali")))


TOP50_CHECKED = "2026-10-03"
DBX_PRICED = "2026-10-06"  # Databricks published GPT-6.1 Sol and Grok 4.7 DBU rates
ENDPOINTS_CHECKED = "2026-10-04"


def checked(cell, day=TOP50_CHECKED):
    """Offers added from the 2026-10-03 top-50 review carry that verification date."""
    if cell["status"] == "priced":
        cell["pricing_checked_at"] = day
        for v in cell.get("variants", []):
            v["pricing_checked_at"] = day
    if cell.get("model_id"):
        cell["model_id_checked_at"] = day
    cell["availability_checked_at"] = day
    return cell


def off_dbx(note="Not in the Databricks supported-models catalog."):
    return unavailable("dbx_models", note)


def add_top50_models(data):
    """arena.ai Best Overall top-50 models that at least one compared platform hosts (reviewed 2026-10-03).

    Models sold only through their maker's API (Muse Spark, Grok 4.5, Step 5, Hy3 / Hy4, MiMo,
    Inkling Small) are not listed. Gemini 4 Argon was added after its public Agent Platform launch.
    """
    m = data["models"]
    data["source_meta"].update({
        "aws_gpt54": dict(url="https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-54.html", label="Bedrock GPT-5.4 pricing and regions"),
        "minimax": dict(url="https://platform.minimax.io/docs/pricing/overview", label="MiniMax API pricing"),
        "mistral": dict(url="https://docs.mistral.ai/models/model-cards/mistral-medium-3-5-26-04", label="Mistral Medium 3.5 model card"),
    })
    data["groups"]["other"] = dict(label="Other", title="Other labs")
    nexus = m["anthropic/claude-opus-5"]["platforms"]["fireworks"]["note"]
    no_cloud = {pl: unavailable(src, "Not in the reviewed " + name + " price list.") for pl, src, name in
                [("bedrock", "aws", "Bedrock"), ("azure_foundry", "azure", "Azure Foundry"), ("gcloud", "vertex", "Vertex"),
                 ("fireworks", "fireworks", "Fireworks serverless")]}
    for key, name, short, i, o, cr, cw, cw1h, dbx_id, extra in [
            ("anthropic/claude-fable-5", "Claude Fable 5", "Fable 5", 10, 50, 1, 12.5, 20, "databricks-claude-fable-5", []),
            ("anthropic/claude-opus-4.8", "Claude Opus 4.8", "Opus 4.8", 5, 25, 0.5, 6.25, 10, "databricks-claude-opus-4-8",
             [variant("Fast mode", 10, 50, service="priority")]),
            # Reviewed 2026-10-09 for the arena.ai WebDev top 50: Opus 4.8's rates on every platform, without fast mode.
            ("anthropic/claude-opus-4.7", "Claude Opus 4.7", "Opus 4.7", 5, 25, 0.5, 6.25, 10, "databricks-claude-opus-4-7", []),
            ("anthropic/claude-opus-4.6", "Claude Opus 4.6", "Opus 4.6", 5, 25, 0.5, 6.25, 10, "databricks-claude-opus-4-6", [])]:
        regional = [round(x * 1.1, 6) for x in (i, o, cr, cw, cw1h)]
        official = offer(i, o, cr, cw, cw1h, src="anthropic", tier="Claude API")
        official["variants"] = [variant("Batch −50%", i / 2, o / 2, service="batch"), *extra]
        bedrock = offer(i, o, cr, cw, cw1h, src="aws_fm", tier="Global cross-region", billing_sku=name + " (Amazon Bedrock Edition)")
        bedrock["variants"] = [variant("Regional +10%", *regional, scope="regional")]
        vertex = offer(i, o, cr, cw, cw1h, src="vertex", tier="Global endpoint")
        vertex["variants"] = [variant("Regional endpoint +10%", *regional, scope="regional")]
        m[key] = dict(name=name, short=short, maker="Anthropic", group="anthropic", oss=False, badges=["Added"], ctx=None,
            platforms=dict(databricks=offer(i, o, cr, cw, cw1h, src="dbx_prop", tier="Standard pay-per-token", model_id=dbx_id,
                                            model_id_source="dbx_models", dbu_rate_basis=0.07),
                           official=official, bedrock=bedrock, gcloud=vertex,
                           azure_foundry=pending("Not in the reviewed Microsoft Foundry list of current Claude models.", "azure_claude"),
                           fireworks=unavailable("fireworks_nexus", nexus), alicloud=unavailable("ali")))

    dbx54 = offer(2.5, 15, 0.25, src="dbx_prop", tier="Standard · short context", model_id="databricks-gpt-5-4", model_id_source="dbx_models",
                  dbu_rate_basis=0.07, context_threshold=272000, long_context=rates(5, 22.5, 0.5))
    dbx54["variants"] = [variant("Priority", 5, 30, 0.5, service="priority")]
    api54 = offer(2.5, 15, 0.25, src="openai", tier="Standard · short context", model_id="gpt-5.4", context_threshold=272000,
                  long_context=rates(5, 22.5, 0.5), storage=0)
    api54["variants"] = [variant("Batch / Flex −50%", 1.25, 7.5, 0.13, service="flex", long_context=rates(2.5, 11.25, 0.25)),
                         variant("Fast mode", 5, 30, 0.5, service="priority")]
    m["openai/gpt-5.4"] = dict(name="GPT-5.4", short="GPT-5.4", maker="OpenAI", group="openai", oss=False, badges=["Added"], ctx=None,
        platforms=dict(databricks=dbx54, official=api54,
            bedrock=offer(2.75, 16.5, 0.275, src="aws_gpt54", tier="In-region only (+10% over OpenAI list)", model_id="openai.gpt-5.4",
                          context_threshold=272000, long_context=rates(5.5, 24.75, 0.55), scope="regional",
                          regions="Mantle in-region: us-east-1, us-east-2, us-west-2 and GovCloud (US-West, priced higher)."),
            azure_foundry=pending("Not in the reviewed Azure Foundry retail price list.", "azure"),
            gcloud=unavailable("vertex", "No GPT on Vertex (gpt-oss only)."), fireworks=unavailable("fireworks_nexus", nexus),
            alicloud=unavailable("ali")))

    dbx36 = offer(0.75, 3.75, 0.075, src="dbx_prop", tier="Intro promo (−50%) until 31 Dec 2026", model_id="databricks-gemini-3-6-flash",
                  model_id_source="dbx_models", dbu_rate_basis=0.07)
    dbx36["variants"] = [variant("From 1 Jan 2027", 1.5, 7.5, 0.15), variant("Priority", 1.35, 6.75, 0.135, service="priority")]
    api36 = offer(0.75, 3.75, 0.075, src="google", tier="Paid tier · intro until 31 Dec 2026", model_id="gemini-3.6-flash",
                  note="Cache storage $0.50 / million token-hours through 31 Dec 2026, then $1.00.")
    api36["variants"] = [variant("From 1 Jan 2027", 1.5, 7.5, 0.15), variant("Batch", 0.375, 1.875, 0.0375, service="batch"),
                         variant("Priority", 1.35, 6.75, 0.135, service="priority")]
    vx36 = offer(0.75, 3.75, 0.075, src="vertex", tier="Global endpoint · intro until 31 Dec 2026", model_id="gemini-3.6-flash")
    vx36["variants"] = [variant("From 1 Jan 2027", 1.5, 7.5, 0.15), variant("Priority", 1.35, 6.75, 0.135, service="priority"),
                        variant("Flex / Batch −50%", 0.375, 1.875, 0.0375, service="flex"),
                        variant("Non-global +10%", 0.825, 4.125, 0.0825, scope="regional")]
    m["google/gemini-3.6-flash"] = dict(name="Gemini 3.6 Flash", short="Gemini 3.6 Flash", maker="Google", group="google", oss=False,
        badges=["Added"], ctx=None, warn="Intro price ends 31 Dec 2026, then $1.50 / $7.50",
        platforms=dict(databricks=dbx36, official=api36, gcloud=vx36,
                       bedrock=unavailable("aws"), azure_foundry=unavailable("azure"),
                       fireworks=unavailable("fireworks_nexus", m["google/gemini-3.7-flash"]["platforms"]["fireworks"]["note"]),
                       alicloud=unavailable("ali")))

    dbx52 = offer(1.4, 4.4, 0.26, src="dbx_oss", tier="Standard pay-per-token", model_id="databricks-glm-5-2", model_id_source="dbx_models",
                  dbu_rate_basis=0.07)
    dbx52["variants"] = [variant("Priority", 2.45, 7.7, 0.455, service="priority")]
    az52 = offer(1.54, 4.84, 0.15, src="azure", tier="Data Zone · FW GLM 5.2 (Fireworks-hosted)", scope="data-zone",
                 billing_sku="FW GLM 5.2 Inp / Outp / Cache Inp DZ")
    az52["variants"] = [variant("Fast · Data Zone", 2.31, 7.26, 0.231, scope="data-zone", service="priority")]
    ali52 = offer(1.1, 3.851, src="ali", tier="Global scope", model_id="glm-5.2")
    ali52["variants"] = [variant("International (Singapore)", 1.4, 4.4), variant("US (Virginia)", 1.4, 4.4, scope="regional")]
    m["zai/glm-5.2"] = dict(name="GLM 5.2", short="GLM 5.2", maker="Z.ai", group="oss", oss=True, badges=["Added"], ctx=None,
        platforms=dict(databricks=dbx52, official=offer(1.4, 4.4, 0.26, src="zai", tier="Z.ai API", model_id="glm-5.2",
                                                        note="Cache storage free for a limited time."),
            bedrock=unavailable("aws", "Bedrock tops out at GLM 5."), azure_foundry=az52,
            gcloud=offer(1.4, 4.4, 0.14, src="vertex", tier="Vertex MaaS", scope="unverified"),
            fireworks=unavailable("fireworks", "Fireworks serverless lists GLM 5.3 and 5.3 Flash, not 5.2."), alicloud=ali52))
    m["zai/glm-5.2"]["platforms"]["bedrock"]["alt"] = dict(m["zai/glm-5.3"]["platforms"]["bedrock"]["alt"])

    def qwen(key, name, short, group, global_rates, variants, tier="Global scope", fireworks=None, note=None):
        cells = {}
        for pl, label in [("official", "Alibaba Model Studio · " + tier), ("alicloud", tier)]:
            cells[pl] = offer(*global_rates, src="ali", tier=label, model_id=key.split("/", 1)[1], note=note)
            cells[pl]["variants"] = [variant(*v[:3], **v[3]) for v in variants]
        m[key] = dict(name=name, short=short, maker="Alibaba Qwen", group=group, oss=group == "oss", badges=["Added"], ctx=None,
            platforms=dict(databricks=off_dbx(), **cells, bedrock=no_cloud["bedrock"], azure_foundry=no_cloud["azure_foundry"],
                           gcloud=no_cloud["gcloud"], fireworks=fireworks or no_cloud["fireworks"]))

    fw38 = offer(2, 6, 0.25, src="fireworks", tier="Serverless Standard")
    fw38["variants"] = [variant("Priority", 3, 9, 0.375, service="priority")]
    qwen("qwen/qwen3.8-max", "Qwen3.8 Max", "Qwen3.8 Max", "other", (1.65, 4.951), [("International (Singapore)", 2, 6, {})], fireworks=fw38)
    # Arena ranks "Qwen3.8 Flash Next"; Model Studio's current Flash model is qwen3.8-flash (reviewed 2026-10-09).
    qwen("qwen/qwen3.8-flash", "Qwen3.8 Flash", "Qwen3.8 Flash", "other", (0.113, 0.382), [("International (Singapore)", 0.15, 0.47, {})],
         note="Arena lists it as Qwen3.8 Flash Next; Model Studio sells qwen3.8-flash, and the match is not confirmed.")
    for c in m["qwen/qwen3.8-flash"]["platforms"].values():
        if c["status"] == "priced":
            c["model_match"] = "unverified"
    qwen("qwen/qwen3.7-max", "Qwen3.7 Max", "Qwen3.7 Max", "other", (1.65, 4.951),
         [("International (Singapore)", 2.5, 7.5, {}), ("US (Virginia)", 2.5, 7.5, dict(scope="regional"))])
    qwen("qwen/qwen3.7-plus", "Qwen3.7 Plus", "Qwen3.7 Plus", "other", (0.276, 1.101), [("International (Singapore) ≤256K", 0.4, 1.6, {})],
         tier="Global scope ≤256K", note="List price shown; Model Studio lists limited-time discounts (Global: daytime 20% off, night 60% off) with no end date.")
    qwen("qwen/qwen3.8-27b", "Qwen3.8 27B", "Qwen3.8 27B", "oss", (0.5, 3), [], tier="International (Singapore)",
         note="Open weights (Apache 2.0). China (Beijing) lists $0.424 / $1.696.")

    mm = offer(0.3, 1.2, 0.06, src="minimax", tier="Standard · ≤512K input", model_id="MiniMax-M3", context_threshold=512000,
               long_context=rates(0.6, 2.4, 0.12), note="Permanent 50% off list ($0.60 / $2.40).")
    mm["variants"] = [variant("Priority (1.5×)", 0.45, 1.8, 0.09, service="priority", long_context=rates(0.9, 3.6, 0.18))]
    fwm = offer(0.3, 1.2, 0.06, src="fireworks", tier="Serverless Standard")
    fwm["variants"] = [variant("Priority", 0.45, 1.8, 0.09, service="priority")]
    m["minimax/minimax-m3"] = dict(name="MiniMax M3", short="MiniMax M3", maker="MiniMax", group="oss", oss=True, badges=["Added"], ctx=None,
        platforms=dict(databricks=off_dbx(), official=mm, fireworks=fwm,
            azure_foundry=offer(0.33, 1.32, 0.066, src="azure", tier="Data Zone · FW MiniMax 3 (Fireworks-hosted)", scope="data-zone"),
            bedrock=unavailable("aws", "Bedrock lists MiniMax M2, M2.1 and M2.5, not M3."),
            gcloud=unavailable("vertex", "Vertex MaaS lists MiniMax-M2."),
            alicloud=unavailable("ali", "Model Studio lists MiniMax-M2.5 (China only).")))
    m["minimax/minimax-m3"]["platforms"]["gcloud"]["alt"] = dict(name="MiniMax-M2", short="M2", **{"in": 0.3, "out": 1.2})

    az35 = offer(1.5, 7.5, src="azure", tier="Global Standard", billing_sku="Azure Mistral Models · MM3.5 Inp / Outp glbl")
    az35["variants"] = [variant("Data Zone", 1.65, 8.25, scope="data-zone")]
    m["mistral/mistral-medium-3.5"] = dict(name="Mistral Medium 3.5", short="Mistral Med 3.5", maker="Mistral", group="oss", oss=True,
        badges=["Added"], ctx="256K", about="Open weights (Modified MIT)",
        platforms=dict(databricks=off_dbx(), official=offer(1.5, 7.5, src="mistral", tier="Mistral API", model_id="mistral-medium-3-5"),
            azure_foundry=az35, bedrock=no_cloud["bedrock"], fireworks=no_cloud["fireworks"], alicloud=unavailable("ali"),
            gcloud=unavailable("vertex", "Vertex MaaS lists Mistral Medium 3.")))
    m["mistral/mistral-medium-3.5"]["platforms"]["gcloud"]["alt"] = dict(name="Mistral Medium 3", short="Medium 3", **{"in": 0.4, "out": 2.0})

    for key in ("anthropic/claude-fable-5", "anthropic/claude-opus-4.8", "openai/gpt-5.4", "google/gemini-3.6-flash", "zai/glm-5.2",
                "qwen/qwen3.8-max", "qwen/qwen3.7-max", "qwen/qwen3.7-plus", "qwen/qwen3.8-27b", "minimax/minimax-m3", "mistral/mistral-medium-3.5"):
        for pl, c in m[key]["platforms"].items():
            m[key]["platforms"][pl] = checked(copy.deepcopy(c))
    for key in ("qwen/qwen3.8-flash", "anthropic/claude-opus-4.7", "anthropic/claude-opus-4.6"):
        for pl, c in m[key]["platforms"].items():
            m[key]["platforms"][pl] = checked(copy.deepcopy(c), "2026-10-09")


REGION_LEVELS = ("in-region", "geo", "global", "unknown", "none")


def apply_endpoints(data):
    """Endpoints, regions, Hong Kong / Taiwan, notes, IDs and extra tiers for the detail cards.

    endpoints.json holds the reviewed details per model and platform; endpoints-auto.json holds the
    region lists that update-endpoints.py reads from Databricks' official region tables.
    A spec may price a new offer ("offer"), set fields on the listed offer ("base"), replace its variants ("variants"), patch
    variants by label ("patch"), add variants ("add") and describe where it runs:
    regions = [[geography, level, label, text]] (level / label may be lists for one line with
    several endpoint types), hk / tw = [state, text], notes = [[kind, text]], ids = [text].
    """
    curated = json.loads((HERE / "endpoints.json").read_text())
    auto = json.loads((HERE / "endpoints-auto.json").read_text())
    proven = json.loads((HERE / "prices-auto.json").read_text()).get("changes", [])
    data["_proven"] = []
    for sid, meta in curated.get("_sources", {}).items():
        data["source_meta"][sid] = dict(meta)
    for key, model in data["models"].items():
        for pl, cell in model["platforms"].items():
            spec = curated.get(key, {}).get(pl)
            if spec:
                apply_spec(cell, spec, data["source_meta"])
            if pl == "bedrock" and key in auto.get("bedrock", {}) and cell.get("endpoints"):
                # Regions, Hong Kong and Taiwan follow the Bedrock model card (update-endpoints.py).
                card = auto["bedrock"][key]
                cell["endpoints"].update(regions=card["regions"], hk=card["hk"], tw=card["tw"],
                                         checked_at=max(cell["endpoints"]["checked_at"], card.get("changed_at", "")))
            mine = [e for e in proven if e["model"] == key and e["platform"] == pl]
            news = [e for e in mine if e["offer"] == "new"]
            if news and cell.get("status") != "priced":
                data["_proven"].append(new_offer(cell, news[-1], model.get("name", key), data["source_meta"]))
            mine = [e for e in mine if e["offer"] != "new"]
            if mine and cell.get("status") == "priced":
                # Before Databricks' regional tiers are derived, so they follow a proven base rate.
                label = data.get("platform_meta", {}).get(pl, {}).get("label", pl)
                data["_proven"] += apply_proven(cell, mine, model.get("name", key), label, regional_uplift=pl == "databricks")
            if pl == "databricks" and cell["status"] in ("priced", "unverified"):
                dbx_endpoints(cell, auto["databricks"].get(key), spec)


def apply_spec(cell, spec, source_meta):
    day = spec["checked_at"]
    if "unavailable" in spec:
        # The platform stopped selling the model, or never did (with the source that shows it).
        alt = cell.get("alt")
        cell.clear()
        cell.update(unavailable(spec["unavailable"]["src"], spec["unavailable"].get("note")), availability_checked_at=day,
                    url=source_meta[spec["unavailable"]["src"]]["url"])
        if alt:
            cell["alt"] = alt
        return
    if "offer" in spec:
        # A newly priced offer (the platform did not sell the model before).
        o = dict(spec["offer"])
        new = offer(o.pop("in"), o.pop("out"), o.pop("cache_read", None), o.pop("cache_write", None), o.pop("cache_write_1h", None), **o)
        new.update(pricing_checked_at=day, availability_checked_at=day, url=source_meta[new["src"]]["url"])
        cell.clear()
        cell.update(new)
    for field, value in spec.get("base", {}).items():
        cell[field] = value
    if spec.get("base") and any(f in spec["base"] for f in RATE_FIELDS):
        cell["pricing_checked_at"] = day
    if "variants" in spec:
        cell["variants"] = [make_variant(v, day) for v in spec["variants"]]
    for label, fields in spec.get("patch", {}).items():
        match = [v for v in cell.get("variants", []) if v["label"] == label]
        if len(match) != 1:
            raise ValueError("No single variant labelled " + label)
        match[0].update(fields)
        if any(f in fields for f in RATE_FIELDS):
            match[0]["pricing_checked_at"] = day
    cell.setdefault("variants", []).extend(make_variant(v, day) for v in spec.get("add", []))
    if not cell["variants"]:
        del cell["variants"]
    if spec.get("reverified"):
        # Every price in this cell was re-checked against its source on that day.
        for each in [cell, *cell.get("variants", [])]:
            if cell["status"] == "priced":
                each["pricing_checked_at"] = day
        cell["availability_checked_at"] = day
    if "regions" in spec:
        cell.pop("regions", None)
        cell["endpoints"] = dict(checked_at=day, src=spec.get("src", []), regions=spec["regions"], hk=spec["hk"], tw=spec["tw"],
                                 notes=spec.get("notes", []), ids=spec.get("ids", []), cache_write=spec.get("cache_write", "not-listed"))
        if spec.get("card"):
            cell["endpoints"]["card"] = spec["card"]


def finish_variants(data):
    """IDs and defaults for variants added or replaced from endpoints.json."""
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


FIELD_NAMES = {"in": "input", "out": "output", "cache_read": "cache read", "cache_write": "cache write", "cache_write_1h": "1-hour cache write", "cache_write_12h": "12-hour cache write"}


def find_offer(cell, path):
    """(offer that carries the date, rates dict) for a prices-auto.json path: "base", "variant:<label>",
    either followed by "/long_context"."""
    long_context = path.endswith("/long_context")
    head = path.removesuffix("/long_context") if long_context else path
    if head == "base":
        offer = cell
    else:
        offer = next((v for v in cell.get("variants", []) if "variant:" + v.get("label", "") == head), None)
    if offer is None:
        return None, None
    rates = offer.get("long_context") if long_context else offer
    return (offer, rates) if isinstance(rates, dict) else (None, None)


def apply_proven(cell, edits, name, platform, regional_uplift=False):
    """Applies the rates the daily check proved (prices-auto.json) to one offer; returns change-log lines.
    With regional_uplift (Databricks), a regional (⌖) tier that mirrors the edited rate at +10% follows it."""
    log = []
    for e in edits:
        offer, rates = find_offer(cell, e["offer"])
        if rates is None or rates.get(e["field"]) is None or abs(rates[e["field"]] - e["new"]) < 1e-9:
            continue  # the tier is gone, or the reviewed data already has the new rate
        if abs(rates[e["field"]] - e["old"]) > 1e-9:
            continue  # the reviewed data has moved on since the check
        rates[e["field"]] = e["new"]
        offer["pricing_checked_at"] = e["date"]
        if regional_uplift:
            for v in cell.get("variants", []):
                if v.get("comparison_scope") != "regional" or v.get("service_tier") != offer.get("service_tier", "standard"):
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
    cell.clear()
    cell.update(offer(r["in"], r["out"], r.get("cache_read"), r.get("cache_write"), r.get("cache_write_1h"), src=src, tier="Standard pay-per-token",
                      model_id=e.get("model_id"), model_id_source="dbx_models", dbu_rate_basis=0.07))
    cell.update(pricing_checked_at=e["date"], availability_checked_at=e["date"], model_id_checked_at=e["date"], url=source_meta.get(src, {}).get("url"))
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


def make_variant(v, day):
    v = dict(v)
    price_day = v.pop("pricing_checked_at", day)
    out = variant(v.pop("label"), v.pop("in"), v.pop("out"), v.pop("cache_read", None), v.pop("cache_write", None), v.pop("cache_write_1h", None),
                  scope=v.pop("scope", "global"), service=v.pop("service", "standard"), **v)
    out["pricing_checked_at"] = price_day
    return out


def dbx_endpoints(cell, found, spec):
    """Databricks regions come from its region tables; notes follow from the regions and DBU table.

    Offers group as the default endpoint and regional processing (⌖). With regional processing on,
    every DBU rate of a ⌖ model is 10% higher, Priority included (the price page's stated rule).
    """
    if cell["status"] == "priced":
        variants = cell.setdefault("variants", [])
        cell["endpoint"] = "Default"
        regional = [v for v in variants if v.get("comparison_scope") == "regional"]
        priority = [v for v in variants if v.get("service_tier") == "priority" and v.get("comparison_scope") != "regional"]
        uplift = lambda offer: {f: round(offer[f] * 1.1, 6) for f in RATE_FIELDS if f in offer}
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
            v["endpoint"] = "Regional processing ⌖" if v.get("comparison_scope") == "regional" else "Default"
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
    notes.append(["Billing", "DBU list rate $0.07 per DBU; committed-use discounts lower it."])
    if cell["status"] == "priced":
        policy = "priced" if M_valid(cell.get("cache_write")) else "input-rate" if M_valid(cell.get("cache_read")) else "no-caching"
    else:
        policy = "not-listed"
    extra = spec or {}
    cell.pop("regions", None)
    cell["endpoints"] = dict(checked_at=(found or {}).get("changed_at") or REVIEWED,
                             src=["dbx_region", "dbx_region_azure", "dbx_region_gcp"],
                             regions=regions or [],
                             hk=(found or {}).get("hk") or ["unknown", "Not in Databricks' region tables yet"],
                             tw=(found or {}).get("tw") or ["unknown", "Not in Databricks' region tables yet"],
                             notes=extra.get("notes", []) + notes, ids=[cell["model_id"]] if cell.get("model_id") else [],
                             cache_write=extra.get("cache_write", policy))


def M_valid(v):
    return isinstance(v, (int, float)) and v >= 0


def corrections(data):
    m = data["models"]
    fireworks = {
        "deepseek/deepseek-v4-pro": ("https://fireworks.ai/models/deepseek-ai/deepseek-v4-pro-0813", "accounts/fireworks/models/deepseek-v4-pro-0813"),
        "deepseek/deepseek-v4-flash": ("https://fireworks.ai/models/deepseek-ai/deepseek-v4-flash-0731", "accounts/fireworks/models/deepseek-v4-flash-0731"),
        "moonshot/kimi-k2.7": ("https://fireworks.ai/models/fireworks/kimi-k2p7-code", "accounts/fireworks/models/kimi-k2p7-code"),
    }
    for key, (url, model_id) in fireworks.items():
        m[key]["platforms"]["fireworks"] = dict(status="dedicated", model_id=model_id, url=url, src="fireworks_models",
            model_id_source="fireworks_models", model_id_checked_at=REVIEWED, availability_checked_at=REVIEWED, pricing_checked_at=None,
            note="Serverless is not supported. Serverless deprecation began 25 Sep 2026; dedicated GPU deployment remains available.")
    retirement = {
        "tml/inkling": ("2026-10-30", ["GLM 5.3", "Kimi K3"], REVIEWED),
        "deepseek/deepseek-v4-pro": ("2026-10-30", ["DeepSeek V4.1 Flash"], REVIEWED),
        "moonshot/kimi-k2.7": ("2026-10-30", ["Kimi K3"], REVIEWED),
        "deepseek/deepseek-v4-flash": ("2026-11-05", ["DeepSeek V4.1 Flash"], "2026-10-07"),
        "deepseek/deepseek-v4.1-flash": ("2026-11-19", ["DeepSeek V4.1 Flash (1017)"], "2026-10-21"),
        # 11 Nov 2026: the catalog deprecates GLM 5.2 and the retirement policy names GLM 5.3.
        "zai/glm-5.2": ("2027-02-04", ["GLM 5.3"], "2026-11-11"),
        # 14 Nov 2026: the catalog and retirement policy retire Gemini 3.6 Flash pay-per-token
        # on 19 Nov 2026, redirecting calls to Gemini 3.8 Flash at identical prices.
        "google/gemini-3.6-flash": ("2026-11-19", ["Gemini 3.8 Flash"], "2026-11-14"),
    }
    for key in ("deepseek/deepseek-v4-pro", "deepseek/deepseek-v4-flash"):
        day, _, _ = retirement[key]
        retirement[key] = (day, ["DeepSeek V4.1 Flash (1017)"], "2026-10-21")
    for key, (day, replacements, seen) in retirement.items():
        c = m[key]["platforms"]["databricks"]
        c["retires_on"] = day
        c["replacement"] = replacements
        c["retirement_src"] = "dbx_retirement"
        c["availability_checked_at"] = seen
        m[key]["warn"] = "Retires on Databricks " + pretty(day) + " · use " + " or ".join(replacements)
    for key in ("openai/gpt-6-sol", "openai/gpt-6-luna"):
        c = m[key]["platforms"]["bedrock"]
        c["regions"] = "Runtime global cross-region from US / APAC; Mantle in-region in us-east-1 (N. Virginia). Runtime has no direct in-region invocation."
        c["note"] = "Mantle regional access and runtime cross-region access use different endpoints."
        c["availability_checked_at"] = REVIEWED
    az = m["deepseek/deepseek-v4-pro"]["platforms"]["azure_foundry"]
    az["model_match"] = "unverified"
    az["comparison_note"] = "Azure's V4 Pro price is genuine, but its snapshot is not confirmed as Databricks' 0813 checkpoint."
    az["pricing_checked_at"] = REVIEWED
    az["snapshot"] = "Unconfirmed"
    az["billing_sku"] = "DeepSeek V4 Pro · Global Standard"
    for v in az.get("variants", []):
        v["model_match"] = "unverified"
        v["comparison_note"] = az["comparison_note"]


def enrich_context_and_promotions(data):
    for key, m in data["models"].items():
        group = m["group"]
        for pl, c in m["platforms"].items():
            if c["status"] != "priced":
                continue
            if pl == "databricks":
                c.setdefault("dbu_rate_basis", 0.07)
            variants = c.get("variants", [])
            if group == "openai":
                c.setdefault("context_threshold", 272000)
                for v in variants:
                    if "Long context" in v["label"]:
                        # Only the long-context rates the source lists; no derived cache-write rate.
                        c["long_context"] = {k: v[k] for k in RATE_FIELDS if k in v}
                        v["context_only"] = True
                if pl == "bedrock" and key != "openai/gpt-6.1-sol":
                    c["has_long_context"] = True
                    # No inherited competitor context multiplier without an exact rate check.
                if pl == "official":
                    c.setdefault("cache_storage", 0)
                # Batch / Flex cache charges and per-tier long-context rates were omitted from the
                # legacy JSON. They stay unverified; never derive them from the Standard tier.
            if group == "google":
                for v in variants:
                    if "Long context" in v["label"] or v["label"].startswith(">200K"):
                        c["context_threshold"] = 200000
                        c["long_context"] = {k: v[k] for k in RATE_FIELDS if k in v}
                        v["context_only"] = True
                if key == "google/gemini-3.1-pro" and pl == "databricks":
                    after = rates(2.5, 15, 0.25)
                    after["long_context"] = rates(5, 22.5, 0.5)
                    promo(c, "2027-01-31", after, "Databricks 20% promotion", "Standard pay-per-token")
                if key in ("google/gemini-3.8-flash", "google/gemini-3.7-flash", "google/gemini-3.6-flash"):
                    list_tier = "Standard pay-per-token" if pl == "databricks" else c["tier"].split(" · intro")[0]
                    promo(c, "2026-12-31", rates(1.5, 7.5, 0.15), "Flash introductory promotion", list_tier)
                    if key == "google/gemini-3.8-flash" and pl == "official":
                        # Gemini API pricing, reviewed 2026-10-15: storage also changes on Jan 1.
                        c["promotion"]["after"]["cache_storage"] = 1
                    for v in variants:
                        if "From 1 Jan" in v["label"]:
                            v["future_only"] = True
                        elif not v.get("promotion"):
                            promo(v, "2026-12-31", {k: round(v[k] * 2, 6) for k in RATE_FIELDS if k in v}, "Flash introductory promotion", v["label"])
                if pl == "official" and key == "google/gemini-3.1-pro":
                    c["cache_storage"] = 4.5
                if pl == "gcloud":
                    c["cache_storage"] = 4.5 if key == "google/gemini-3.1-pro" else 1
            if key == "openai/gpt-5.6-sol" and pl in ("databricks", "official"):
                after = rates(5, 30, 0.5, 6.25)
                after["long_context"] = rates(10, 45, 1, 12.5)
                # 5 Nov 2026: OpenAI's page extends its promotional rates to 30 Nov; Databricks'
                # own DBU footnote still ends them on 21 Nov, so the platforms keep their own dates.
                promo(c, "2026-11-21" if pl == "databricks" else "2026-11-30", after, "GPT-5.6 Sol promotion", c["tier"])
                # Future nonstandard tiers are not extrapolated from Standard.
                for v in variants:
                    if not v.get("context_only"):
                        v["valid_through"] = "2026-11-21" if pl == "databricks" else "2026-11-30"
            for n, v in enumerate(variants):
                v.setdefault("id", "variant-" + str(n))
                v.setdefault("model_match", c.get("model_match", "confirmed"))
                v.setdefault("pricing_checked_at", c["pricing_checked_at"])
                v.setdefault("comparison_scope", c.get("comparison_scope", "global"))
                v.setdefault("service_tier", c.get("service_tier", "standard"))
                if "List from" in v["label"]:
                    v["future_only"] = True
                # A scheduled list price takes effect the day after the promotion it follows.
                if v.get("future_only") and c.get("promotion"):
                    v["effective_from"] = shift(c["promotion"]["ends_on"], 1)
            c["url"] = c.get("url") or data["source_meta"].get(c.get("src"), {}).get("url")
            if not c["url"]:
                # A dated source is mandatory for any priced offer.
                raise ValueError("Missing source for " + key + " / " + pl)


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


def add_gemini4(data):
    """Public GA Gemini 4 Argon, official prices and model cards reviewed 2026-10-14."""
    day = "2026-10-14"
    model_source = "gcp_gemini_4_argon"
    data["source_meta"][model_source] = dict(
        url="https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/4-argon",
        label="Gemini 4 Argon model, caching and regions")
    data["source_meta"]["api_google_gemini_4_argon"] = dict(
        url="https://ai.google.dev/gemini-api/docs/models/gemini-4-argon", label="Gemini API 4 Argon model")
    platforms = {pl: pending("No verified Gemini 4 Argon offer in the reviewed platform sources.",
                            data["models"]["google/gemini-3.8-flash"]["platforms"][pl].get("src"))
                 for pl in PLATFORMS}
    for pl, src in (("official", "google"), ("gcloud", "vertex")):
        cell = offer(2, 10, 0.1, src=src, tier="Standard · introductory pricing", model_id="gemini-4-argon")
        promo(cell, "2026-11-30", rates(4, 20, 0.2), "Introductory pricing", "Standard")
        variants = []
        tiers = [("priority", 3.6, 18, 0.18), ("batch", 1, 5, 0.05)]
        if pl == "official":
            tiers.append(("flex", 1, 5, 0.05))
        else:
            v = variant("US / EU multi-region · Standard", 2.2, 11, 0.11, scope="geographic", endpoint="US / EU multi-region")
            promo(v, "2026-11-30", rates(4.4, 22, 0.22), "50% credits back on net spend", "US / EU multi-region · Standard")
            variants.append(v)
        for service, i, o, cr in tiers:
            v = variant("Global · " + service.title(), i, o, cr, service=service, endpoint="Global")
            promo(v, "2026-11-30", rates(i * 2, o * 2, cr * 2), "Introductory pricing", "Global · " + service.title())
            variants.append(v)
            if pl == "gcloud":
                v = variant("US / EU multi-region · " + service.title(), round(i * 1.1, 6), round(o * 1.1, 6),
                            round(cr * 1.1, 6), service=service, scope="geographic", endpoint="US / EU multi-region")
                promo(v, "2026-11-30", rates(round(i * 2.2, 6), round(o * 2.2, 6), round(cr * 2.2, 6)),
                      "50% credits back on net spend", "US / EU multi-region · " + service.title())
                variants.append(v)
        cell["variants"] = variants
        cell["model_id_source"] = model_source if pl == "gcloud" else "api_google_gemini_4_argon"
        cell["model_id_checked_at"] = day
        cell["endpoints"] = dict(checked_at=day,
            src=[model_source, "gcp_pricing"] if pl == "gcloud" else ["api_google_gemini_4_argon", "google"],
            regions=[["Global", "global" if pl == "gcloud" else "unknown", "Global", "Public Gemini 4 Argon endpoint"]],
            hk=["none", "No single-region Hong Kong endpoint"] if pl == "gcloud" else ["unknown", "No verified processing residency"],
            tw=["none", "No single-region Taiwan endpoint"] if pl == "gcloud" else ["unknown", "No verified processing residency"],
            notes=[["Context", "Unified input and output limit: 1,048,576 tokens. Synchronous output up to 65,536; long decode can extend output within the unified limit. No separate long-context price band is listed."],
                   ["Caching", "Implicit caching only; explicit cache writes and storage are not supported."],
                   ["Promotion", "Introductory rates end 30 Nov 2026; published list rates apply from 1 Dec 2026."],
                   ["Version", "gemini-4-argon; publicly available GA from 13 Oct 2026. Cyber Permissive is a separate allowlisted model."],
                   ["Tiers", "Gemini API Contributor is an invite-only private preview with data contribution; its discounted prices are excluded from the general-access comparison."]],
            ids=["gemini-4-argon"], cache_write="input-rate")
        if pl == "gcloud":
            cell["promotion"]["label"] = "50% credits back on net spend"
            cell["endpoints"]["regions"] += [
                ["Americas", "geo", "US multi-region", "US endpoint; processing stays in the US (+10%)"],
                ["Europe", "geo", "EU multi-region", "EU endpoint; processing stays in the EU (+10%)"]]
            cell["endpoints"]["notes"] = [n for n in cell["endpoints"]["notes"] if n[0] != "Tiers"]
            cell["endpoints"]["notes"] += [["Lifecycle", "Agent Platform retirement is October 13, 2027 or later; this is a lower bound, not an exact shutdown date, and does not set the Gemini API retirement date."],
                                            ["Product", "AlphaEvolve is a separate product. Its table lists Gemini model input / output at $4 / $20 per 1M tokens and AlphaEvolve agent input / output at $8 / $40; these are product columns, not context bands."],
                                            ["Caching", "Implicit caching requires at least 4,096 tokens (model card reviewed 21 Oct 2026); durable caching is enabled by default."],
                                            ["Tiers", "Standard, Priority and Batch; Flex is not listed as supported on this model card."]]
        platforms[pl] = checked(cell, day)
    for cell in platforms.values():
        cell["availability_checked_at"] = day
    # Availability is confirmed independently of pricing: neither DBU table lists Argon yet.
    platforms["databricks"] = dict(
        pending("Available through pay-per-token with cross-geography routing enabled; "
                "no Gemini 4 Argon rates are published in the checked Databricks DBU tables.",
                "dbx_prop", model_id="databricks-gemini-4-argon", available=True),
        model_id_source="dbx_models", model_id_checked_at="2026-10-17",
        availability_checked_at="2026-10-17", model_match="confirmed")
    data["models"]["google/gemini-4-argon"] = dict(name="Gemini 4 Argon", short="Gemini 4 Argon", maker="Google",
        group="google", oss=False, model_key="google/gemini-4-argon", ctx="1M unified", badges=["Added"], platforms=platforms)


def review_october21(data):
    """Official pricing and prompt-caching guide, reviewed 2026-10-21.

    OpenAI's 12h writes cost 2.5x input (twice the published 30m write rate),
    including the existing tier, context and regional multipliers. Other platforms
    have independent cache policies and must not inherit this TTL or its rates.
    """
    for key in ("openai/gpt-6.1-sol", "openai/gpt-6-astra", "openai/gpt-6-sol",
                "openai/gpt-6-luna", "openai/gpt-5.6-sol", "openai/gpt-5.6-terra", "openai/gpt-5.6-luna"):
        c = data["models"][key]["platforms"]["official"]
        if key == "openai/gpt-5.6-sol":
            # The maker publishes only the promotional rates through this date
            # (extended from 21 Nov to 30 Nov on 5 Nov 2026). Databricks' independently
            # published post-promotion rates remain separate.
            c.pop("promotion", None)
            c["valid_through"] = "2026-11-30"
        for o in [c, *c.get("variants", [])]:
            o["cache_write_12h"] = round(o["cache_write"] * 2, 6)
            o["pricing_checked_at"] = "2026-10-21"
            if o.get("long_context"):
                o["long_context"]["cache_write_12h"] = round(o["long_context"]["cache_write"] * 2, 6)
        c["endpoints"]["cache_write_ttl"] = "30m"
        c["endpoints"]["notes"] = [n for n in c["endpoints"]["notes"] if n[0] != "Caching"] + [
            ["Caching", "Responses API writes: 30m (default) costs 1.25x input; 12h costs 2.5x input. These are total write rates, not surcharges. Reads cost the same for either lifetime. Minimum cacheable prefix: 1,024 tokens."]]
    c = data["models"]["deepseek/deepseek-v4.1-flash"]["platforms"]["databricks"]
    if c.get("model_id") != "databricks-deepseek-v4-1-flash-1017":
        c["endpoints"]["ids"].append("databricks-deepseek-v4-1-flash-1017 (separate checkpoint; priced in the DBU table)")
    c["endpoints"]["notes"].append(["Checkpoint review · 21 Oct 2026, updated 13 Nov",
        "Databricks lists a separate DeepSeek V4.1 Flash (1017) endpoint with text and image input. Since the 21 Oct review, the OSS DBU table prices it: Standard 4.286/17.143/0.100 and Priority 7.500/30.000/0.175 DBU per million tokens — at $0.07/DBU $0.30/$1.20/$0.007 Standard (the rates shown here) and $0.525/$2.10/$0.01225 Priority (shown as the Priority tier; the arena model is the 1017 snapshot). The original databricks-deepseek-v4-1-flash endpoint retires on 19 Nov 2026 in pay-per-token and provisioned-throughput modes; the 1017 endpoint is its published replacement."])
    c = data["models"]["google/gemini-4-argon"]["platforms"]["gcloud"]
    c["availability_checked_at"] = "2026-10-21"
    c["endpoints"]["checked_at"] = "2026-10-21"
    c["endpoints"]["notes"].append(["Region review · 21 Oct 2026",
        "The model card also lists London (europe-west2) and Singapore (asia-southeast1) for ML processing and Provisioned Throughput. Separate single-region per-token rates have not been verified; these endpoints are not added to price comparisons."])


def add_terra61(data):
    """Exact GPT-6.1 Terra sources reviewed 29 Oct; no predecessor prices or regions."""
    day = "2026-10-29"
    direct = offer(1, 5, 0.05, 1.25, src="openai_terra61", tier="Standard · ≤272K input",
                   model_id="gpt-6.1-terra", context_threshold=272000,
                   long_context=dict(rates(2, 7.5, 0.1, 2.5), cache_write_12h=5), cache_write_12h=2.5)
    direct["variants"] = [
        variant("Fast", 2, 10, 0.1, 2.5, service="priority", cache_write_12h=5,
                long_context=dict(rates(4, 15, 0.2, 5), cache_write_12h=10)),
        variant("Batch", 0.5, 2.5, 0.025, 0.625, service="batch", cache_write_12h=1.25,
                long_context=dict(rates(1, 3.75, 0.05, 1.25), cache_write_12h=2.5)),
        variant("Flex", 0.5, 2.5, 0.025, 0.625, service="flex", cache_write_12h=1.25,
                long_context=dict(rates(1, 3.75, 0.05, 1.25), cache_write_12h=2.5)),
        variant("Regional processing +10%", 1.1, 5.5, 0.055, 1.375, scope="regional", cache_write_12h=2.75,
                long_context=dict(rates(2.2, 8.25, 0.11, 2.75), cache_write_12h=5.5)),
    ]
    for v in direct["variants"]:
        v["endpoint"] = "Regional processing" if v["comparison_scope"] == "regional" else "Global (api.openai.com)"
    dbx = offer(1, 5, 0.05, 1.25, src="dbx_prop", tier="Standard · short context",
                model_id="databricks-gpt-6-1-terra", model_id_source="dbx_models", dbu_rate_basis=0.07,
                context_threshold=272000, long_context=rates(2, 7.5, 0.1, 2.5))
    dbx["variants"] = [
        variant("Priority", 2, 10, 0.1, 2.5, service="priority", long_context=rates(4, 15, 0.2, 5)),
        variant("Regional processing ⌖ +10%", 1.1, 5.5, 0.055, 1.375, scope="regional"),
    ]
    aws = offer(1, 5, 0.05, 1.25, src="aws_terra61", tier="Global cross-region · runtime",
                model_id="openai.gpt-6.1-terra", context_threshold=272000, long_context=rates(2, 7.5, 0.1, 2.5))
    aws["variants"] = [
        variant("Mantle in-region (us-east-1)", 1.1, 5.5, 0.055, 1.375, scope="regional", long_context=rates(2.2, 8.25, 0.11, 2.75)),
        variant("US geographic cross-region", 1.1, 5.5, 0.055, 1.375, scope="geographic", long_context=rates(2.2, 8.25, 0.11, 2.75)),
    ]
    platforms = dict(official=direct, databricks=dbx, bedrock=aws,
        azure_foundry=pending("The regional catalog lists version 2026-10-26; exact token prices remain unverified.",
                              "az_learn_regions", "gpt-6.1-terra", True),
        gcloud=unavailable("vertex", "No closed GPT-6.1 Terra offer verified."),
        fireworks=unavailable("fireworks_nexus", "Nexus uses your provider key; no Fireworks per-token offer verified."),
        alicloud=unavailable("ali", "No closed GPT-6.1 Terra offer verified."))
    data["models"]["openai/gpt-6.1-terra"] = dict(name="GPT-6.1 Terra", short="GPT-6.1 Terra", maker="OpenAI",
        group="openai", oss=False, ctx="1.05M", badges=["Added"],
        about="Visual reasoning, computer use and writing", platforms={pl: checked(c, day) for pl, c in platforms.items()})


def add_kimi_k31_pro(data):
    """Kimi K3.1 Pro (arena #9, 'Kimi K3.1 Pro (Max)') added 5 Nov from Fireworks and the
    Moonshot API; Bedrock's Kimi K3.1 Pro - Highspeed offer added 8 Nov from its model card
    and the Bedrock pricing page; no Kimi K3 price is copied into the newer checkpoint."""
    day = "2026-11-05"
    api = offer(2, 10, 0.2, 2, 4, src="moonshot", tier="Moonshot API", model_id="kimi-k3.1-pro",
                note="Automatic context caching: 5-minute write $2.00, 1-hour write $4.00.")
    api["variants"] = [
        variant("Highspeed", 4, 20, 0.2, 4, 8, service="priority", endpoint="Highspeed"),
        variant("Batch", 1.2, 6, service="batch", endpoint="Batch API"),
    ]
    fw = offer(2, 10, 0.2, src="fireworks", tier="Serverless Standard",
               model_id="accounts/fireworks/models/kimi-k3p1-pro")
    fw["variants"] = [variant("Serverless · Priority", 3, 15, 0.3, service="priority", endpoint="Serverless")]
    # Bedrock sells the Highspeed tier only; its Global CRIS Standard rates match Moonshot's
    # own Highspeed prices. Priority is 1.75x and Flex 0.5x Standard; the card scopes the
    # multipliers to the Global and US CRIS base rates, so no IN Priority/Flex is inferred.
    aws = offer(4, 20, 0.2, 5, src="aws_pricing_page", tier="Global CRIS · Standard",
                model_id="moonshotai.kimi-k3.1")
    aws["variants"] = [
        variant("US CRIS · Standard", 4.4, 22, 0.22, 5.5, scope="geographic", endpoint="US CRIS"),
        variant("IN CRIS · Standard", 4.4, 22, 0.22, 5.5, scope="geographic", endpoint="IN CRIS"),
        variant("Global CRIS · Priority", 7, 35, 0.35, 8.75, service="priority", endpoint="Global CRIS"),
        variant("US CRIS · Priority", 7.7, 38.5, 0.385, 9.625, scope="geographic", service="priority", endpoint="US CRIS"),
        variant("Global CRIS · Flex", 2, 10, 0.1, 2.5, service="flex", endpoint="Global CRIS"),
        variant("US CRIS · Flex", 2.2, 11, 0.11, 2.75, scope="geographic", service="flex", endpoint="US CRIS"),
    ]
    platforms = dict(official=api, fireworks=fw,
        databricks=pending("Pay-per-token in us-east-1 (endpoint databricks-kimi-k3-1-pro); the DBU tables publish no K3.1 Pro rates yet.",
                           "dbx_models", "databricks-kimi-k3-1-pro", True),
        bedrock=aws,
        azure_foundry=unavailable("az_learn_regions", "Azure's directly sold Kimi models stop at K2.7 Code; no K3.1 Pro listing verified."),
        gcloud=unavailable("vertex", "Vertex MaaS offers Kimi K2 Thinking; no K3.1 Pro."),
        alicloud=unavailable("ali", "Model Studio pricing lists kimi-k3 and K2.x; no K3.1 Pro."))
    data["models"]["moonshot/kimi-k3.1-pro"] = dict(name="Kimi K3.1 Pro", short="K3.1 Pro", maker="Moonshot",
        group="oss", oss=True, ctx="1M", badges=["Added"],
        about="2.8T MoE · 104B active · vision",
        platforms={pl: checked(c, "2026-11-08" if pl == "bedrock" else day) for pl, c in platforms.items()})


def add_gemini4_carbon(data):
    """Gemini 4 Carbon (arena #3, 'Gemini 4 Carbon (High)') added 11 Nov 2026 from the
    Gemini API and Vertex pricing tables. Introductory rates run through 30 Nov 2026 and
    the published list rates apply from 1 Dec; the checked rates match Gemini 4 Argon's
    tiers exactly. Vertex non-global (US / EU multi-region) rows are +10%. Carbon Cyber
    Permissive is a separate allowlisted model excluded from the promotion; the invite-only
    Contributor tier is excluded from the general-access comparison."""
    day = "2026-11-11"
    platforms = {pl: pending("No verified Gemini 4 Carbon offer in the reviewed platform sources.",
                             data["models"]["google/gemini-4-argon"]["platforms"][pl].get("src"))
                 for pl in PLATFORMS}
    for pl, src in (("official", "google"), ("gcloud", "vertex")):
        cell = offer(2, 10, 0.1, src=src, tier="Standard · introductory pricing", model_id="gemini-4-carbon")
        promo(cell, "2026-11-30", rates(4, 20, 0.2), "Introductory pricing", "Standard")
        variants = []
        tiers = [("priority", 3.6, 18, 0.18), ("batch", 1, 5, 0.05)]
        if pl == "official":
            tiers.append(("flex", 1, 5, 0.05))
        else:
            v = variant("US / EU multi-region · Standard", 2.2, 11, 0.11, scope="geographic", endpoint="US / EU multi-region")
            promo(v, "2026-11-30", rates(4.4, 22, 0.22), "50% credits back on net spend", "US / EU multi-region · Standard")
            variants.append(v)
        for service, i, o, cr in tiers:
            v = variant("Global · " + service.title(), i, o, cr, service=service, endpoint="Global")
            promo(v, "2026-11-30", rates(i * 2, o * 2, cr * 2), "Introductory pricing", "Global · " + service.title())
            variants.append(v)
            if pl == "gcloud":
                v = variant("US / EU multi-region · " + service.title(), round(i * 1.1, 6), round(o * 1.1, 6),
                            round(cr * 1.1, 6), service=service, scope="geographic", endpoint="US / EU multi-region")
                promo(v, "2026-11-30", rates(round(i * 2.2, 6), round(o * 2.2, 6), round(cr * 2.2, 6)),
                      "50% credits back on net spend", "US / EU multi-region · " + service.title())
                variants.append(v)
        cell["variants"] = variants
        cell["endpoints"] = dict(checked_at=day,
            src=[src, "gcp_locations"] if pl == "gcloud" else [src],
            regions=[["Global", "global" if pl == "gcloud" else "unknown", "Global",
                      "Public Gemini 4 Carbon endpoint" if pl == "gcloud" else "Gemini API global endpoint"]],
            hk=["none", "No single-region Hong Kong endpoint"] if pl == "gcloud" else ["unknown", "No verified processing residency"],
            tw=["none", "No single-region Taiwan endpoint"] if pl == "gcloud" else ["unknown", "No verified processing residency"],
            notes=[["Context", "Unified 1M-token context window with long decode, per the Gemini 4 Argon model card's comparison with Carbon; no separate long-context price band is listed."],
                   ["Caching", "Implicit caching only (explicit cache writes and storage are not supported); cache reads cost 5% of the tier's input price."],
                   ["Promotion", "Introductory rates end 30 Nov 2026; published list rates apply from 1 Dec 2026."],
                   ["Version", "gemini-4-carbon (GA). Carbon Cyber Permissive is a separate allowlisted model and is excluded from the promotion."],
                   ["Tiers", "Standard, Priority and Batch; Flex is listed on the Gemini API only. The Gemini API Contributor tier is an invite-only private preview and is excluded."]],
            ids=["gemini-4-carbon"], cache_write="input-rate")
        if pl == "gcloud":
            cell["promotion"]["label"] = "50% credits back on net spend"
            cell["endpoints"]["regions"] += [
                ["Americas", "geo", "US multi-region", "US endpoint; processing stays in the US (+10%)"],
                ["Europe", "geo", "EU multi-region", "EU endpoint; processing stays in the EU (+10%)"]]
        platforms[pl] = checked(cell, day)
    for cell in platforms.values():
        cell["availability_checked_at"] = day
    data["models"]["google/gemini-4-carbon"] = dict(name="Gemini 4 Carbon", short="Gemini 4 Carbon", maker="Google",
        group="google", oss=False, model_key="google/gemini-4-carbon", ctx="1M unified", badges=["Added"], platforms=platforms)


def add_gemini4_hydrogen(data):
    """Gemini 4 Hydrogen (arena #10, 'Gemini 4 Hydrogen (High)') added 14 Nov 2026 from the
    Gemini API and Vertex pricing tables. Unlike Argon and Carbon, no introductory or
    promotional pricing is published for Hydrogen; the checked rates are list rates:
    Standard $1.50 / $7.50, Priority $2.70 / $13.50, Batch $0.75 / $3.75, cache reads 5%
    of the tier's input. Vertex non-global (US / EU multi-region) rows are +10%. Caching is
    implicit-only on the Gemini API; Vertex lists cache-write prices (1.25x the tier's
    input) effective 12 Jan 2027, with no cache-write charge published before that date.
    The invite-only Contributor tier is excluded from the general-access comparison.
    Databricks' catalog lists databricks-gemini-4-hydrogen pay-per-token (text input only);
    neither checked DBU table prices it, so availability is recorded without rates."""
    day = "2026-11-14"
    platforms = {pl: pending("No verified Gemini 4 Hydrogen offer in the reviewed platform sources.",
                             data["models"]["google/gemini-4-argon"]["platforms"][pl].get("src"))
                 for pl in PLATFORMS}
    for pl, src in (("official", "google"), ("gcloud", "vertex")):
        cell = offer(1.5, 7.5, 0.075, src=src, tier="Standard", model_id="gemini-4-hydrogen")
        variants = []
        tiers = [("priority", 2.7, 13.5, 0.135), ("batch", 0.75, 3.75, 0.0375)]
        if pl == "official":
            tiers.append(("flex", 0.75, 3.75, 0.0375))
        else:
            variants.append(variant("US / EU multi-region · Standard", 1.65, 8.25, 0.0825,
                                    scope="geographic", endpoint="US / EU multi-region"))
        for service, i, o, cr in tiers:
            variants.append(variant("Global · " + service.title(), i, o, cr, service=service, endpoint="Global"))
            if pl == "gcloud":
                variants.append(variant("US / EU multi-region · " + service.title(), round(i * 1.1, 6), round(o * 1.1, 6),
                                        round(cr * 1.1, 6), service=service, scope="geographic", endpoint="US / EU multi-region"))
        cell["variants"] = variants
        cell["endpoints"] = dict(checked_at=day,
            src=[src, "gcp_locations"] if pl == "gcloud" else [src],
            regions=[["Global", "global" if pl == "gcloud" else "unknown", "Global",
                      "Public Gemini 4 Hydrogen endpoint" if pl == "gcloud" else "Gemini API global endpoint"]],
            hk=["none", "No single-region Hong Kong endpoint"] if pl == "gcloud" else ["unknown", "No verified processing residency"],
            tw=["none", "No single-region Taiwan endpoint"] if pl == "gcloud" else ["unknown", "No verified processing residency"],
            notes=[["Context", "Unified 1M-token context window (1,048,576) with long decode, per the Gemini 4 Hydrogen model page; no separate long-context price band is listed."],
                   ["Caching", "Implicit caching only on the Gemini API (explicit cache writes are not supported); cache reads cost 5% of the tier's input price."] if pl == "official" else
                   ["Caching", "Cache reads cost 5% of the tier's input price. Vertex lists cache-write prices at 1.25x the tier's input effective 12 Jan 2027; no cache-write charge is published before that date, so the card shows none."],
                   ["Version", "gemini-4-hydrogen (GA). No introductory or promotional pricing is published for Hydrogen; the listed rates are list rates."],
                   ["Tiers", "Standard, Priority and Batch; Flex is listed on the Gemini API only. The Gemini API Contributor tier is an invite-only private preview and is excluded."]],
            ids=["gemini-4-hydrogen"], cache_write="input-rate" if pl == "official" else "not-listed")
        if pl == "gcloud":
            cell["endpoints"]["regions"] += [
                ["Americas", "geo", "US multi-region", "US endpoint; processing stays in the US (+10%)"],
                ["Europe", "geo", "EU multi-region", "EU endpoint; processing stays in the EU (+10%)"]]
        platforms[pl] = checked(cell, day)
    for cell in platforms.values():
        cell["availability_checked_at"] = day
    data["models"]["google/gemini-4-hydrogen"] = dict(name="Gemini 4 Hydrogen", short="Gemini 4 H", maker="Google",
        group="google", oss=False, model_key="google/gemini-4-hydrogen", ctx="1M unified", badges=["Added"], platforms=platforms)
    dbx = data["models"]["google/gemini-4-hydrogen"]["platforms"]["databricks"]
    dbx.clear()
    dbx.update(
        pending("Available through Unity Gateway pay-per-token (system.ai.gemini-4-hydrogen, text input only); no Gemini 4 Hydrogen "
                "rates are published in the checked Databricks DBU tables.",
                "dbx_prop", model_id="databricks-gemini-4-hydrogen", available=True),
        model_id_source="dbx_models", model_id_checked_at=day,
        availability_checked_at=day, model_match="confirmed")


def add_muse_models(data):
    """Meta's Muse models on Vertex partner pricing (arena #19/#20/#30/#34), added 11 Nov 2026.

    One price table covers Meta's models: Muse Spark 1.3 and Muse Wonder 1.0 are fixed-price;
    Muse Ember 1.0 is tiered at 200K input tokens. Arena names 'Muse Wonder (Max)' and
    'Muse Ember (Max)' carry no version; the compared offers are the 1.0 versions listed there.
    No maker API or other compared platform sells them (Muse Spark Open's Fireworks preview
    ended 29 Oct 2026 and is a different model)."""
    day = "2026-11-11"
    for key, name, short, i, o, cr, extra in [
            ("meta/muse-spark-1.3", "Muse Spark 1.3", "Muse Spark 1.3", 1.25, 4.25, 0.15, {}),
            ("meta/muse-wonder", "Muse Wonder 1.0", "Muse Wonder", 4.0, 20.0, 0.2, {}),
            ("meta/muse-ember", "Muse Ember 1.0", "Muse Ember", 0.1, 0.5, 0.004,
             dict(context_threshold=200000, long_context=rates(0.3, 1.5, 0.012)))]:
        gc = offer(i, o, cr, src="vertex_partner", tier="Vertex partner · pay-as-you-go", scope="unverified", **extra)
        gc["comparison_note"] = "Price is verified; this partner offer's processing scope is not confirmed."
        gc["endpoints"] = dict(checked_at=day, src=["vertex_partner"], regions=[],
            hk=["unknown", "No Muse endpoint location data in the checked sources"],
            tw=["unknown", "No Muse endpoint location data in the checked sources"],
            notes=[["Pricing", "Model Garden partner pricing lists one price per model; Muse Spark 1.3 and Muse Wonder 1.0 are fixed-price regardless of length, Muse Ember 1.0 charges long-context rates above 200K input tokens."],
                   ["Caching", "Cache-hit prices are listed per model ($0.15 Spark 1.3, $0.20 Wonder 1.0, $0.004 / $0.012 Ember 1.0); no cache-write price is published."],
                   ["IDs", "Vertex model IDs for the Muse models are not published in the checked sources."]],
            ids=[], cache_write="not-listed")
        platforms = dict(gcloud=checked(gc, day),
            official=unavailable("vertex_partner", "Meta publishes no Muse maker-API price list; the checked sources sell Muse models only through Vertex."),
            databricks=unavailable("dbx_models", "The Databricks catalog lists no Muse model."),
            bedrock=unavailable("aws", "Bedrock lists no Muse model."),
            azure_foundry=unavailable("az_learn_fireworks", "The Fireworks on Foundry catalog lists no Muse model."),
            fireworks=unavailable("fireworks", "Fireworks serverless pricing lists no Muse model; the Muse Spark Open preview ended 29 Oct 2026 and is a separate model."),
            alicloud=unavailable("ali", "Model Studio lists no Muse model."))
        data["models"][key] = dict(name=name, short=short, maker="Meta", group="other", oss=False,
                                   model_key=key, badges=["Added"], platforms=platforms)


def review_november11(data):
    """Issue #50 review, 11 Nov 2026.

    The Fireworks on Foundry catalog added pay-per-token listings whose prices are absent
    from the checked Azure retail meters, so availability is recorded without prices:
    FW-Kimi-K3.1-Pro (new) and FW-DeepSeek-V4.1-Flash-1017 (a separate checkpoint; no rate
    is copied from the non-1017 offer). FW-MiniMax-M3 pay-per-token retires 24 Nov 2026
    (PTU may continue). GLM 5.3 Flash also gains a PTU row, which is not a per-token offer.
    Anthropic's Fable 5.2 / Mythos 5.2 launch changes no tracked rate: every tracked Claude
    price is unchanged, the new models are outside the arena top 50, and the cache-read
    shares stay 2.5% (Fable/Mythos 5.x) and 5% (Opus/Sonnet 5.5). Inkling 2 Small's Tinker
    serverless ID drops its ':sampling-nvfp4' suffix with unchanged rates; it is a different
    model from the tracked Inkling, so no offer changes."""
    day = "2026-11-11"
    m = data["models"]
    k31 = m["moonshot/kimi-k3.1-pro"]["platforms"]["azure_foundry"]
    k31.clear()
    k31.update(pending("The Fireworks on Foundry catalog lists FW-Kimi-K3.1-Pro pay-per-token (Global Standard) GA "
                       "and provisioned throughput; Azure publishes no per-token prices for it in the checked sources.",
                       "az_learn_fireworks", model_id="FW-Kimi-K3.1-Pro", available=True),
               availability_checked_at=day)
    ds = m["deepseek/deepseek-v4.1-flash"]["platforms"]["azure_foundry"]
    ds["endpoints"]["notes"].append(["Checkpoint · 11 Nov 2026",
        "The catalog also lists FW-DeepSeek-V4.1-Flash-1017 pay-per-token GA (Global Standard), a separate "
        "checkpoint with no Azure prices published; no rate is copied from the non-1017 offer."])
    ds["endpoints"]["ids"].append("FW-DeepSeek-V4.1-Flash-1017 (separate checkpoint; no Azure prices published)")
    ds["endpoints"]["checked_at"] = day
    mm = m["minimax/minimax-m3"]["platforms"]["azure_foundry"]
    mm["retires_on"] = "2026-11-24"
    mm["replacement"] = ["FW-DeepSeek-V4.1-Flash"]
    mm["retirement_src"] = "az_learn_fireworks"
    mm["endpoints"]["notes"].append(["Retirement · 11 Nov 2026",
        "Pay-per-token (Data Zone Standard) retires 24 Nov 2026; the catalog recommends FW-DeepSeek-V4.1-Flash. "
        "Provisioned throughput may remain available after that date."])
    mm["endpoints"]["checked_at"] = day
    gf = m["zai/glm-5.3-flash"]["platforms"]["azure_foundry"]
    gf["endpoints"]["notes"].append(["Tiers · 11 Nov 2026",
        "The catalog now also lists provisioned throughput (PTU); it is not a per-token offer and adds no compared rate."])
    gf["endpoints"]["checked_at"] = day


def add_fable_52(data):
    """Claude Fable 5.2 (arena #1, 'Claude Fable 5.2 (xHigh)') added 13 Nov 2026 from its own
    verified sources. Anthropic, Bedrock Global CRIS, Vertex global and Databricks all list
    $8 / $40 per million tokens with $0.20 cache reads (2.5% of input), $10 5-minute and
    $16 1-hour writes; Batch is 50% off and Fast mode is $16 / $80 on the maker API
    (Azure also lists claude-fable-5-2-fast). US / EU-resident processing is +10% everywhere.
    Azure Foundry bills the same standard rates through Azure Marketplace CCUs (East US and
    Switzerland Central, Global standard). Databricks' DBU table prices the ⌖ endpoint at
    114.286 / 571.429 / 2.857 / 142.857 / 228.571 DBU per million tokens ($0.07 / DBU);
    queries go through Unity Gateway (system.ai.claude-fable-5-2)."""
    day = "2026-11-13"
    nexus = data["models"]["anthropic/claude-fable-5"]["platforms"]["fireworks"]["note"]
    official = offer(8, 40, 0.2, 10, 16, src="anthropic", tier="Claude API", model_id="claude-fable-5-2")
    official["variants"] = [
        variant("Claude API · global · Batch", 4, 20, 0.1, 5, 8, service="batch", endpoint="Claude API · global"),
        variant("Claude API · global · Fast", 16, 80, 0.4, 20, 32, service="priority",
                endpoint="Claude API · global", tier_label="Fast"),
        variant("US-only inference · Standard", 8.8, 44, 0.22, 11, 17.6, scope="geographic", endpoint="US-only inference"),
        variant("US-only inference · Batch", 4.4, 22, 0.11, 5.5, 8.8, scope="geographic", service="batch",
                endpoint="US-only inference"),
        variant("US-only inference · Fast", 17.6, 88, 0.44, 22, 35.2, scope="geographic", service="priority",
                endpoint="US-only inference", tier_label="Fast"),
    ]
    dbx = offer(8, 40, 0.2, 10, 16, src="dbx_prop", tier="Standard pay-per-token",
                model_id="databricks-claude-fable-5-2", model_id_source="dbx_models", dbu_rate_basis=0.07)
    dbx["variants"] = [variant("Regional processing ⌖ +10%", 8.8, 44, 0.22, 11, 17.6, scope="regional")]
    aws = offer(8, 40, 0.2, 10, 16, src="aws_fm", tier="Global cross-region", model_id="anthropic.claude-fable-5-2")
    aws["variants"] = [variant("Geo CRIS · Standard", 8.8, 44, 0.22, 11, 17.6, scope="geographic", endpoint="Geo CRIS")]
    azure = offer(8, 40, 0.2, 10, 16, src="azure_claude", tier="Global Standard · billed via Azure Marketplace",
                  model_id="claude-fable-5-2", note="Anthropic: Foundry is billed at standard API rates.")
    vertex = offer(8, 40, 0.2, 10, 16, src="vertex", tier="Global endpoint", model_id="claude-fable-5-2")
    vertex["variants"] = [
        variant("US multi-region · Standard", 8.8, 44, 0.22, 11, 17.6, scope="geographic", endpoint="US multi-region"),
        variant("EU multi-region · Standard", 8.8, 44, 0.22, 11, 17.6, scope="geographic", endpoint="EU multi-region"),
        variant("US multi-region · Batch", 4.4, 22, 0.11, 5.5, 8.8, scope="geographic", service="batch",
                endpoint="US multi-region"),
        variant("EU multi-region · Batch", 4.4, 22, 0.11, 5.5, 8.8, scope="geographic", service="batch",
                endpoint="EU multi-region"),
    ]
    platforms = dict(databricks=dbx, official=official, bedrock=aws, azure_foundry=azure, gcloud=vertex,
                     fireworks=unavailable("fireworks_nexus", nexus), alicloud=unavailable("ali"))
    data["models"]["anthropic/claude-fable-5.2"] = dict(
        name="Claude Fable 5.2", short="Fable 5.2", maker="Anthropic", group="anthropic", oss=False, ctx="1M",
        badges=["Added"], note="Cache reads $0.20 (2.5% of input); Fast mode $16 / $80.",
        platforms={pl: checked(c, day) for pl, c in platforms.items()})


def add_qwen4_max(data):
    """Qwen4 Max (arena #6, 'Qwen4-Max (xHigh)') added 18 Nov 2026 from Alibaba Model
    Studio's pricing table. Global scope (US Virginia, Frankfurt, Hong Kong, Tokyo) and
    China (Beijing) list $1.413 / $4.24 per million input/output tokens with published
    cache prices: 5-minute write $1.767, 1-hour write $2.827, explicit/implicit read
    $0.071. International (Singapore) lists $1.5 / $4.5 with $1.875 / $3 / $0.075.
    Beijing adds Batch File at $0.707 / $2.12 (Batch Chat is a limited-time 50% off the
    Global rates). No other compared platform sells qwen4-max: Databricks' catalog, Azure
    Foundry and Vertex MaaS list no Qwen4, and Fireworks serverless tops out at
    qwen3p8-max; no predecessor Qwen3.8 Max rate is copied."""
    day = "2026-11-18"
    cells = {}
    for pl, label in [("official", "Alibaba Model Studio · Global scope"), ("alicloud", "Global scope")]:
        c = offer(1.413, 4.24, 0.071, 1.767, 2.827, src="ali", tier=label, model_id="qwen4-max",
                  note="Published cache prices per million tokens: write $1.767 (5m) / $2.827 (1h), read $0.071.")
        c["variants"] = [variant("International (Singapore)", 1.5, 4.5, 0.075, 1.875, 3.0,
                                 endpoint="International (Singapore)")]
        cells[pl] = c
    platforms = dict(
        databricks=off_dbx(), **cells,
        bedrock=unavailable("aws", "Bedrock lists no Qwen models."),
        azure_foundry=unavailable("azure", "Azure Foundry lists no Qwen models."),
        gcloud=unavailable("vertex", "Vertex MaaS lists Qwen3.x models, not qwen4-max."),
        fireworks=unavailable("fireworks", "Fireworks serverless lists qwen3p8-max, not qwen4-max."))
    data["models"]["qwen/qwen4-max"] = dict(
        name="Qwen4 Max", short="Qwen4 Max", maker="Alibaba Qwen", group="other", oss=False, ctx=None,
        badges=["Added"],
        platforms={pl: checked(c, day) for pl, c in platforms.items()})


def add_mistral_large_4(data):
    """Mistral Large 4 (arena #47, 'Mistral Large 4') added 13 Nov 2026. The maker API prices
    mistral-large-4 at $0.70 / $2.10 per million tokens with $0.07 cached input (MoE, 52B
    active / 1.05T total parameters, 1M context). Azure sells mistral-large-4-latest directly
    (Global Standard and Data Zone Standard across many regions), which qualifies the model for
    the page, but neither the checked Azure retail meters nor Azure's Mistral pricing page
    publish Large 4 per-token prices, so availability is recorded without rates. Bedrock tops
    out at Large 3 and Vertex partner pricing at Medium; neither sells Large 4."""
    day = "2026-11-13"
    api = offer(0.7, 2.1, 0.07, src="api_other_mistral_pricing", tier="Mistral API", model_id="mistral-large-4")
    platforms = dict(
        official=api,
        azure_foundry=dict(
            pending("Azure sells mistral-large-4-latest directly (Global Standard and Data Zone Standard); no Large 4 "
                    "per-token prices are published in the checked Azure retail meters or its Mistral pricing page.",
                    "az_learn_regions", model_id="mistral-large-4-latest", available=True),
            availability_checked_at=day),
        databricks=unavailable("dbx_models", "Not in the Databricks supported-models catalog."),
        bedrock=unavailable("aws", "Bedrock's Mistral listings stop at Large 3; no Large 4."),
        gcloud=unavailable("vertex_partner", "Vertex partner pricing lists Mistral Medium and Small, not Large 4."),
        fireworks=unavailable("fireworks", "Fireworks serverless pricing lists no Mistral model."),
        alicloud=unavailable("ali", "Model Studio lists no Mistral Large 4."))
    data["models"]["mistral/mistral-large-4"] = dict(
        name="Mistral Large 4", short="Mistral Large 4", maker="Mistral", group="oss", oss=False, ctx="1M",
        badges=["Added"], about="MoE · 52B active / 1.05T total · vision",
        platforms={pl: checked(c, day) for pl, c in platforms.items()})


def review_november12(data):
    """Issue #53 review, 13 Nov 2026.

    Databricks' catalog lists databricks-gemini-4-carbon pay-per-token through Unity Gateway
    (system.ai.gemini-4-carbon); neither checked DBU table prices it, so availability is
    recorded without rates and no price is inferred. The endpoint is not yet in Databricks'
    region tables."""
    day = "2026-11-13"
    carbon = data["models"]["google/gemini-4-carbon"]["platforms"]["databricks"]
    carbon.clear()
    carbon.update(
        pending("Available through Unity Gateway pay-per-token (system.ai.gemini-4-carbon); no Gemini 4 Carbon "
                "rates are published in the checked Databricks DBU tables.",
                "dbx_prop", model_id="databricks-gemini-4-carbon", available=True),
        model_id_source="dbx_models", model_id_checked_at=day,
        availability_checked_at=day, model_match="confirmed")


def review_november13(data):
    """Issue #55 review, 13 Nov 2026.

    The OSS DBU table prices DeepSeek V4.1 Flash (1017) Standard and Priority
    (7.500/30.000/0.175 DBU per million tokens at $0.07/DBU). The tracked arena
    model is the 1017 snapshot, so the Priority tier is added to this card as a
    variant; the original endpoint's retirement (19 Nov 2026) is unchanged.
    Vertex's new "Pricing for cache write effective January 12, 2027" notice and
    *** cache-write cells concern untracked models (Gemini 4 Hydrogen, Gemini 2.5
    Flash Image); tracked Google offers show N/A or unchanged cache-write records.
    Tinker's Inkling 2 Small record gained a HuggingFace url with identical rates.
    """
    day = "2026-11-13"
    c = data["models"]["deepseek/deepseek-v4.1-flash"]["platforms"]["databricks"]
    c["variants"] = [dict(variant("Priority · 1017 checkpoint", 0.525, 2.1, 0.01225,
                                  service="priority"), pricing_checked_at=day,
                          model_match="confirmed", endpoint="Default")]


def review_november18(data):
    """Issue #62 follow-up, 18 Nov 2026: Azure's retail meters add an 'Azure Baseten
    Models' product. Its GLM 5.3 and GLM 5.3 Flash Global meters price at Z.ai list
    (cheaper than the +25% Fireworks-hosted meters), so those cards' bases and variants
    come from endpoints.json. Kimi K3's Baseten meters list rates identical to the
    Fireworks-hosted meters in every scope (no rate change). FW-Kimi-K3.1-Pro, recorded
    11 Nov without prices, now has Fireworks-hosted retail meters: Global $2.50 / $12.50
    / $0.25 cached (+25% vs Fireworks direct) and Data Zone US $3.00 / $15.00 / $0.30.
    The spec is re-applied here because review_november11() resets the cell after
    apply_endpoints()."""
    day = "2026-11-18"
    spec = json.loads((HERE / "endpoints.json").read_text())["moonshot/kimi-k3.1-pro"]["azure_foundry"]
    k = data["models"]["moonshot/kimi-k3.1-pro"]["platforms"]["azure_foundry"]
    apply_spec(k, spec, data["source_meta"])


def add_november20(data):
    """Issue #65 review, 20 Nov 2026: three new arena top-50 models added from their own
    verified sources. GPT-6.2 Astra (#3) and GPT-6.2 Sol (#8) launch 17 Nov 2026: OpenAI's
    pricing page (short ≤272K / long >272K, Fast, Batch, no Flex; Ultrafast at 3x Standard
    through 2027-02-28 and 6x from 2027-03-01), Databricks' DBU tables (GPT-6.2 Astra has its
    own rows; GPT-6.2 Sol shares GPT-6.1 Sol's row, so no price is inferred from GPT-6 Sol),
    Bedrock's official price feed and model cards (Global CRIS at list; mantle in-region and
    US geographic at +10%; Ultrafast promo), and Azure's sold-directly list (version
    2026-11-17, no retail meters yet). Gemini 4 Neon (#6) is sold on the Gemini API and
    Vertex at list rates with no promotion; caching is implicit-only on the Gemini API and
    Vertex's cache-write prices are effective 12 Jan 2027. No predecessor price is copied."""
    day = "2026-11-20"
    ultrafast_ends = "2027-02-28"

    for key, name, s_in, s_out, s_cr, s_cw, s_cw12, l_in, l_out, l_cr, l_cw, l_cw12, about in (
        ("openai/gpt-6.2-astra", "GPT-6.2 Astra", 8, 40, 0.4, 10, 20, 16, 60, 0.8, 20, 40,
         "Frontier model for complex, multistep projects"),
        ("openai/gpt-6.2-sol", "GPT-6.2 Sol", 2, 10, 0.1, 2.5, 5, 4, 15, 0.2, 5, 10,
         "Fast, versatile model for everyday coding")):
        short_id = key.split("/", 1)[1]
        direct = offer(s_in, s_out, s_cr, s_cw, src="openai", tier="Standard · ≤272K input",
                       model_id=short_id, context_threshold=272000, cache_write_12h=s_cw12,
                       long_context=dict(rates(l_in, l_out, l_cr, l_cw), cache_write_12h=l_cw12))
        fast = variant("Fast mode", s_in * 2, s_out * 2, s_cr * 2, s_cw * 2, service="priority",
                       endpoint="Fast mode", cache_write_12h=s_cw12 * 2,
                       long_context=dict(rates(l_in * 2, l_out * 2, l_cr * 2, l_cw * 2), cache_write_12h=l_cw12 * 2))
        batch = variant("Batch", s_in / 2, s_out / 2, s_cr / 2, s_cw / 2, service="batch",
                        endpoint="Batch API", cache_write_12h=s_cw12 / 2,
                        long_context=dict(rates(l_in / 2, l_out / 2, l_cr / 2, l_cw / 2), cache_write_12h=l_cw12 / 2))
        regional = variant("Regional processing +10%", round(s_in * 1.1, 6), round(s_out * 1.1, 6),
                           round(s_cr * 1.1, 6), round(s_cw * 1.1, 6), scope="regional",
                           endpoint="Regional processing", cache_write_12h=round(s_cw12 * 1.1, 6),
                           long_context=dict(rates(round(l_in * 1.1, 6), round(l_out * 1.1, 6), round(l_cr * 1.1, 6), round(l_cw * 1.1, 6)),
                                             cache_write_12h=round(l_cw12 * 1.1, 6)))
        ultrafast = variant("Ultrafast", round(s_in * 3, 6), round(s_out * 3, 6), round(s_cr * 3, 6), round(s_cw * 3, 6), service="priority",
                            endpoint="Ultrafast", tier_label="Ultrafast", cache_write_12h=round(s_cw12 * 3, 6),
                            long_context=dict(rates(round(l_in * 3, 6), round(l_out * 3, 6), round(l_cr * 3, 6), round(l_cw * 3, 6)), cache_write_12h=round(l_cw12 * 3, 6)))
        promo(ultrafast, ultrafast_ends,
              dict(rates(round(s_in * 6, 6), round(s_out * 6, 6), round(s_cr * 6, 6), round(s_cw * 6, 6)), cache_write_12h=round(s_cw12 * 6, 6),
                   long_context=dict(rates(round(l_in * 6, 6), round(l_out * 6, 6), round(l_cr * 6, 6), round(l_cw * 6, 6)), cache_write_12h=round(l_cw12 * 6, 6))),
              "Ultrafast promotional 3x pricing", "Ultrafast")
        direct["variants"] = [fast, batch, regional, ultrafast]
        dbx = offer(s_in, s_out, s_cr, s_cw, src="dbx_prop", tier="Standard · short context",
                    model_id="system.ai." + short_id.replace(".", "-"), model_id_source="dbx_models",
                    dbu_rate_basis=0.07, context_threshold=272000,
                    long_context=rates(l_in, l_out, l_cr, l_cw))
        dbx["variants"] = [
            variant("Priority", s_in * 2, s_out * 2, s_cr * 2, s_cw * 2, service="priority",
                    long_context=rates(l_in * 2, l_out * 2, l_cr * 2, l_cw * 2)),
            variant("Regional processing ⌖ +10%", round(s_in * 1.1, 6), round(s_out * 1.1, 6),
                    round(s_cr * 1.1, 6), round(s_cw * 1.1, 6), scope="regional"),
        ]
        aws = offer(s_in, s_out, s_cr, s_cw, src="aws_gpt62", tier="Global CRIS · Standard",
                    model_id="openai." + short_id, context_threshold=272000,
                    long_context=rates(l_in, l_out, l_cr, l_cw))
        aws["variants"] = [
            variant("Mantle in-region (us-east-1)", round(s_in * 1.1, 6), round(s_out * 1.1, 6),
                    round(s_cr * 1.1, 6), round(s_cw * 1.1, 6), scope="regional", endpoint="In-region",
                    long_context=rates(round(l_in * 1.1, 6), round(l_out * 1.1, 6), round(l_cr * 1.1, 6), round(l_cw * 1.1, 6))),
            variant("US CRIS · Standard", round(s_in * 1.1, 6), round(s_out * 1.1, 6),
                    round(s_cr * 1.1, 6), round(s_cw * 1.1, 6), scope="geographic", endpoint="US CRIS",
                    long_context=rates(round(l_in * 1.1, 6), round(l_out * 1.1, 6), round(l_cr * 1.1, 6), round(l_cw * 1.1, 6))),
            variant("Global CRIS · Ultrafast", round(s_in * 3, 6), round(s_out * 3, 6), round(s_cr * 3, 6), round(s_cw * 3, 6),
                    service="priority", endpoint="Global CRIS", tier_label="Ultrafast",
                    long_context=rates(round(l_in * 3, 6), round(l_out * 3, 6), round(l_cr * 3, 6), round(l_cw * 3, 6))),
        ]
        promo(aws["variants"][2], ultrafast_ends,
              dict(rates(round(s_in * 6, 6), round(s_out * 6, 6), round(s_cr * 6, 6), round(s_cw * 6, 6)),
                   long_context=dict(rates(round(l_in * 6, 6), round(l_out * 6, 6), round(l_cr * 6, 6), round(l_cw * 6, 6)))),
              "Ultrafast promotional 3x pricing", "Ultrafast")
        platforms = dict(official=direct, databricks=dbx, bedrock=aws,
            azure_foundry=pending("Azure's sold-directly list has this model (version 2026-11-17); "
                                  "the checked Azure retail meters publish no GPT-6.2 rates yet.",
                                  "az_learn_regions", short_id, True),
            gcloud=unavailable("vertex", "No GPT offer verified in the reviewed Vertex catalog."),
            fireworks=unavailable("fireworks_nexus", "Nexus uses your provider key; no Fireworks per-token offer verified."),
            alicloud=unavailable("ali", "No closed GPT offer in the reviewed Model Studio catalog."))
        data["models"][key] = dict(name=name,
            short=short_id, maker="OpenAI", group="openai", oss=False, ctx="1.05M", badges=["Added"],
            about=about, platforms={pl: checked(c, day) for pl, c in platforms.items()})

    # Gemini 4 Neon (arena #6, 'Gemini 4 Neon (High)') — list rates, no promotion.
    platforms = {pl: pending("No verified Gemini 4 Neon offer in the reviewed platform sources.",
                             data["models"]["google/gemini-4-argon"]["platforms"][pl].get("src"))
                 for pl in PLATFORMS}
    for pl, src in (("official", "google"), ("gcloud", "vertex")):
        cell = offer(3, 15, 0.15, src=src, tier="Standard", model_id="gemini-4-neon")
        variants = []
        tiers = [("priority", 5.4, 27, 0.27), ("batch", 1.5, 7.5, 0.075)]
        if pl == "official":
            tiers.append(("flex", 1.5, 7.5, 0.075))
        else:
            variants.append(variant("US / EU multi-region · Standard", 3.3, 16.5, 0.165,
                                    scope="geographic", endpoint="US / EU multi-region"))
        for service, i, o, cr in tiers:
            variants.append(variant("Global · " + service.title(), i, o, cr, service=service, endpoint="Global"))
            if pl == "gcloud":
                variants.append(variant("US / EU multi-region · " + service.title(), round(i * 1.1, 6), round(o * 1.1, 6),
                                        round(cr * 1.1, 6), service=service, scope="geographic", endpoint="US / EU multi-region"))
        cell["variants"] = variants
        cell["endpoints"] = dict(checked_at=day,
            src=[src, "gcp_locations"] if pl == "gcloud" else [src],
            regions=[["Global", "global" if pl == "gcloud" else "unknown", "Global",
                      "Public Gemini 4 Neon endpoint" if pl == "gcloud" else "Gemini API global endpoint"]],
            hk=["none", "No single-region Hong Kong endpoint"] if pl == "gcloud" else ["unknown", "No verified processing residency"],
            tw=["none", "No single-region Taiwan endpoint"] if pl == "gcloud" else ["unknown", "No verified processing residency"],
            notes=[["Context", "Unified 1M-token context window with long decode, per the Gemini 4 Neon pricing page; no separate long-context price band is listed."],
                   ["Caching", "Implicit caching only on the Gemini API (explicit cache writes are not supported); cache reads cost 5% of the tier's input price."] if pl == "official" else
                   ["Caching", "Cache reads cost 5% of the tier's input price. Vertex lists cache-write prices at 1.25x the tier's input effective 12 Jan 2027; no cache-write charge is published before that date, so the card shows none."],
                   ["Version", "gemini-4-neon (GA). No introductory or promotional pricing is published for Neon; the listed rates are list rates."],
                   ["Tiers", "Standard, Priority and Batch; Flex is listed on the Gemini API only. The Gemini API Contributor tier is an invite-only private preview and is excluded. Neon is not available on the Free tier."]],
            ids=["gemini-4-neon"], cache_write="input-rate" if pl == "official" else "not-listed")
        if pl == "gcloud":
            cell["endpoints"]["regions"] += [
                ["Americas", "geo", "US multi-region", "US endpoint; processing stays in the US (+10%)"],
                ["Europe", "geo", "EU multi-region", "EU endpoint; processing stays in the EU (+10%)"]]
        platforms[pl] = checked(cell, day)
    for cell in platforms.values():
        cell["availability_checked_at"] = day
    data["models"]["google/gemini-4-neon"] = dict(name="Gemini 4 Neon", short="Gemini 4 N", maker="Google",
        group="google", oss=False, model_key="google/gemini-4-neon", ctx="1M unified", badges=["Added"], platforms=platforms)
    data["models"]["google/gemini-4-neon"]["platforms"]["databricks"] = off_dbx()


GATEWAY_ONLY = {
    "google/gemini-4-carbon": "system.ai.gemini-4-carbon",
    "google/gemini-4-neon": "system.ai.gemini-4-neon",
    "anthropic/claude-fable-5.2": "system.ai.claude-fable-5-2",
}


def add_ergo_1_0(data):
    """Amazon Ergo 1.0 (arena #41, 'Ergo') launched 1 Dec 2026: open-weight 1.1T MoE (55B active),
    1M context, hosted on Amazon Bedrock (Global CRIS $1/$3/$0.03/$1.25; US CRIS +10%; Flex and
    Batch billed at the same rates). No other compared platform sells it."""
    day = "2026-12-05"
    aws = offer(1, 3, 0.03, 1.25, src="aws_ergo", tier="Global CRIS · Standard",
                model_id="amazon.ergo-1.0")
    aws["variants"] = [
        variant("Global CRIS · Flex", 1, 3, 0.03, 1.25, service="flex", endpoint="Global CRIS"),
        variant("Global CRIS · Batch", 1, 3, 0.03, 1.25, service="batch", endpoint="Global CRIS"),
        variant("US CRIS · Standard", 1.1, 3.3, 0.033, 1.375, scope="geographic", endpoint="US CRIS"),
        variant("US CRIS · Flex", 1.1, 3.3, 0.033, 1.375, scope="geographic", service="flex", endpoint="US CRIS"),
        variant("US CRIS · Batch", 1.1, 3.3, 0.033, 1.375, scope="geographic", service="batch", endpoint="US CRIS"),
    ]
    platforms = dict(
        bedrock=aws,
        official=unavailable("aws_ergo", "Amazon publishes Ergo 1.0 on Bedrock (plus open weights on Hugging Face); no separate standalone maker API."),
        databricks=unavailable("dbx_models", "Not in the Databricks supported-models catalog."),
        azure_foundry=unavailable("az_learn_regions", "Not in the Azure Foundry catalog."),
        fireworks=unavailable("fireworks", "Not on Fireworks serverless pricing."),
        gcloud=unavailable("vertex_partner", "Not in Vertex partner pricing."),
        alicloud=unavailable("ali", "Not in Alibaba Model Studio pricing."),
    )
    data["models"]["amazon/ergo-1.0"] = dict(
        name="Amazon Ergo 1.0", short="Ergo 1.0", maker="Amazon", group="oss", oss=True,
        ctx="1M", badges=["Added"], about="Open-weight MoE · 55B active / 1.1T total",
        platforms={pl: checked(c, day) for pl, c in platforms.items()},
    )


def review_december04_pre(data):
    """4 Dec 2026 review: fix Databricks Gemini 4 Carbon / Hydrogen / Neon, DeepSeek V4.1 Flash (1017),
    Kimi K3.1 Pro Priority, Grok 4.7 long context, and Gemini 4 non-selling platforms.

    Runs BEFORE apply_endpoints() so Databricks cards pick up their official AWS / Azure / GCP regions
    from endpoints-auto.json and derive +10% regional Priority tiers automatically.
    """
    day = "2026-12-04"

    # Gemini 4 Carbon: Databricks DBU table ("Gemini 4 Argon, 4 Carbon ⌖") prices Standard 71.429 / 357.143 / 3.571
    # ($5 / $25 / $0.25) and Priority 128.571 / 642.857 / 6.429 ($9 / $45 / $0.45) at $0.07/DBU.
    carbon_dbx = offer(5, 25, 0.25, src="dbx_prop", tier="Standard pay-per-token",
                       model_id="databricks-gemini-4-carbon", model_id_source="dbx_models", dbu_rate_basis=0.07)
    carbon_dbx["variants"] = [
        variant("Priority", 9, 45, 0.45, service="priority"),
        variant("Regional processing ⌖ +10%", 5.5, 27.5, 0.275, scope="regional"),
    ]
    data["models"]["google/gemini-4-carbon"]["platforms"]["databricks"] = checked(carbon_dbx, day)

    # Gemini 4 Hydrogen: Databricks DBU table ("Gemini 4 Hydrogen ⌖") prices Standard 26.786 / 133.929 / 1.339
    # ($1.875 / $9.375 / $0.09375; cache write 33.482*** effective 12 Jan 2027) and Priority 48.214 / 241.071 / 2.411 / 60.268
    # ($3.375 / $16.875 / $0.16875 / $4.21875). Catalog lists system.ai.gemini-4-hydrogen (text input only).
    hydrogen_dbx = offer(1.875, 9.375, 0.09375, src="dbx_prop", tier="Standard pay-per-token",
                         model_id="system.ai.gemini-4-hydrogen", model_id_source="dbx_models", dbu_rate_basis=0.07)
    hydrogen_dbx["variants"] = [
        variant("Priority", 3.375, 16.875, 0.16875, 4.21875, service="priority"),
        variant("Regional processing ⌖ +10%", 2.0625, 10.3125, 0.103125, scope="regional"),
    ]
    data["models"]["google/gemini-4-hydrogen"]["platforms"]["databricks"] = checked(hydrogen_dbx, day)

    # Gemini 4 Neon: Databricks catalog lists databricks-gemini-4-neon / system.ai.gemini-4-neon, region tables list
    # system.ai.gemini-4-neon across AWS/Azure/GCP, and DBU table ("Gemini 4 Neon ⌖") prices Standard 53.571 / 267.857 / 2.679
    # ($3.75 / $18.75 / $0.1875; cache write 66.964*** effective 12 Jan 2027) and Priority 96.429 / 482.143 / 4.821 / 120.536
    # ($6.75 / $33.75 / $0.3375 / $8.4375).
    neon_dbx = offer(3.75, 18.75, 0.1875, src="dbx_prop", tier="Standard pay-per-token",
                     model_id="databricks-gemini-4-neon", model_id_source="dbx_models", dbu_rate_basis=0.07)
    neon_dbx["variants"] = [
        variant("Priority", 6.75, 33.75, 0.3375, 8.4375, service="priority"),
        variant("Regional processing ⌖ +10%", 4.125, 20.625, 0.20625, scope="regional"),
    ]
    data["models"]["google/gemini-4-neon"]["platforms"]["databricks"] = checked(neon_dbx, day)

    # Gemini 4 on Bedrock, Azure Foundry, Fireworks and Alibaba: none of those four platforms sells proprietary
    # Google Gemini models (matching Gemini 3.7 / 3.8 Flash).
    for gkey in ("google/gemini-4-argon", "google/gemini-4-carbon", "google/gemini-4-hydrogen", "google/gemini-4-neon"):
        pl_map = data["models"][gkey]["platforms"]
        pl_map["bedrock"] = checked(unavailable("aws", "Bedrock does not offer Google Gemini models."), day)
        pl_map["azure_foundry"] = checked(unavailable("azure", "Azure Foundry does not offer Google Gemini models."), day)
        pl_map["fireworks"] = checked(unavailable("fireworks_nexus", "Fireworks sells open models only; no Google Gemini offer."), day)
        pl_map["alicloud"] = checked(unavailable("ali", "Alibaba Model Studio does not offer Google Gemini models."), day)

    # DeepSeek V4.1 Flash: the original databricks-deepseek-v4-1-flash retired 19 Nov 2026; Databricks replaced it
    # with databricks-deepseek-v4-1-flash-1017 (which matches the arena model), priced in dbx-oss at Standard
    # $0.30 / $1.20 / $0.007 and Priority $0.525 / $2.10 / $0.01225.
    ds = data["models"]["deepseek/deepseek-v4.1-flash"]
    ds.pop("warn", None)
    ds_dbx = ds["platforms"]["databricks"]
    for k in ("retires_on", "replacement", "retirement_src"):
        ds_dbx.pop(k, None)
    ds_dbx.update(model_id="databricks-deepseek-v4-1-flash-1017", model_id_checked_at=day,
                  pricing_checked_at=day, availability_checked_at=day,
                  **rates(0.3, 1.2, 0.007))
    ds_dbx["variants"] = [dict(variant("Priority · 1017 checkpoint", 0.525, 2.1, 0.01225, service="priority"),
                               pricing_checked_at=day, model_match="confirmed", endpoint="Default")]

    # Kimi K3.1 Pro on Databricks: dbx-oss lists Standard $2 / $10 / $0.20, Priority $3.50 / $17.50 / $0.35, ⌖ +10%.
    kimi_dbx = offer(2, 10, 0.2, src="dbx_oss", tier="Standard pay-per-token",
                     model_id="databricks-kimi-k3-1-pro", model_id_source="dbx_models", dbu_rate_basis=0.07)
    kimi_dbx["variants"] = [
        variant("Priority", 3.5, 17.5, 0.35, service="priority"),
        variant("Regional processing ⌖ +10%", 2.2, 11, 0.22, scope="regional"),
    ]
    data["models"]["moonshot/kimi-k3.1-pro"]["platforms"]["databricks"] = checked(kimi_dbx, day)

    # Grok 4.7 on Databricks: dbx-prop lists Short context 35.714/107.143/8.929 ($2.50/$7.50/$0.625 list,
    # $2/$6/$0.50 with 20% promo through 2027-01-31) and Long context (>=200K) 71.429/214.286/17.857
    # ($5/$15/$1.25 list, $4/$12/$1 with 20% promo through 2027-01-31).
    g47_dbx = data["models"]["xai/grok-4.7"]["platforms"]["databricks"]
    g47_dbx["context_threshold"] = 200000
    g47_dbx["context_threshold_inclusive"] = True
    g47_dbx["long_context"] = rates(4, 12, 1)
    if g47_dbx.get("promotion"):
        g47_dbx["promotion"]["after"]["long_context"] = rates(5, 15, 1.25)
    for v in g47_dbx.get("variants", []):
        if v.get("comparison_scope") == "regional":
            v["long_context"] = rates(4.4, 13.2, 1.1)
            if v.get("promotion"):
                v["promotion"]["after"]["long_context"] = rates(5.5, 16.5, 1.375)


def gateway_ids(data):
    """List the Unity Gateway model service name first for models whose serving endpoint cannot be queried directly."""
    for key, name in GATEWAY_ONLY.items():
        cell = data["models"][key]["platforms"]["databricks"]
        e = cell["endpoints"]
        e["ids"] = [name + " (Unity Gateway model service name; use it in requests)",
                    *[i + " (catalog endpoint; direct queries are not supported)" if i == cell["model_id"] else i for i in e["ids"]]]


def review_december04_post(data):
    """Clear expired Nov-2026 promotion/valid_through flags on GPT-5.6 Sol after its post-promo list rates
    were verified on both Databricks (dbx-prop) and OpenAI (openai-pricing)."""
    day = "2026-12-04"
    data["models"]["openai/gpt-5.6-sol"].pop("warn", None)
    for pl in ("databricks", "official"):
        c = data["models"]["openai/gpt-5.6-sol"]["platforms"][pl]
        c.pop("promotion", None)
        c.pop("valid_through", None)
        c["pricing_checked_at"] = day
        c["availability_checked_at"] = day
        for v in c.get("variants", []):
            v.pop("valid_through", None)
            v["pricing_checked_at"] = day
    argon_api = data["models"]["google/gemini-4-argon"]["platforms"]["official"]
    if argon_api.get("endpoints"):
        argon_api["endpoints"]["notes"] = [n for n in argon_api["endpoints"]["notes"] if n[0] != "Deprecation"] + [
            ["Deprecation", "Gemini 4 Argon is deprecated on the Gemini API; effective 15 Dec 2026 requests automatically route to Gemini 4 Carbon at identical $4 / $20 list rates."]]
    ink_api = data["models"]["tml/inkling"]["platforms"]["official"]
    if ink_api.get("endpoints"):
        ink_api["endpoints"]["notes"] = [n for n in ink_api["endpoints"]["notes"] if n[0] != "Retirement"] + [
            ["Retirement", "Thinking Machines Tinker lists Inkling (64K and 256K) as retiring 14 Dec 2026."]]


def build():
    data = json.loads((HERE / "seed-data.json").read_text())
    data.pop("fetched_at", None)
    data.update(schema=4, reviewed_at=max(REVIEWED, DBX_PRICED),
                basis="Each cell shows the platform's cheapest standard (real-time, on-demand) text-token price for the confirmed model version, "
                      "in any region or processing scope. Δ compares it with Databricks' cheapest standard price. Batch, Flex, Priority and "
                      "off-peak prices are listed in the row details and are not compared.")
    sources = {
        "dbx_retirement": ("https://docs.databricks.com/aws/en/machine-learning/retired-models-policy", "Databricks retirement dates and replacements"),
        "anthropic_models": ("https://platform.claude.com/docs/en/about-claude/models/overview", "Anthropic model IDs by platform"),
        "aws_gpt61": ("https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-6-1-sol.html", "Bedrock GPT-6.1 Sol pricing, endpoints and context tiers"),
        "aws_grok47": ("https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-xai-grok-4-7.html", "Bedrock Grok 4.7 endpoints and service tiers"),
        "aws_grok46": ("https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-xai-grok-4-6.html", "Bedrock Grok 4.6 endpoints and service tiers"),
        "xai_47": ("https://docs.x.ai/developers/models/grok-4.7", "xAI Grok 4.7 pricing"),
        "xai_46": ("https://docs.x.ai/developers/models/grok-4.6", "xAI Grok 4.6 pricing"),
        "aws_gpt62": ("https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrockFoundationModels/current/us-east-1/index.json",
                      "Bedrock GPT-6.2 Astra / GPT-6.2 Sol price feed (with the model cards)"),
        "aws_ergo": ("https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-ergo-1-0.html",
                     "Bedrock Amazon Ergo 1.0 model card and pricing"),
    }
    for sid, (url, label) in sources.items():
        data["source_meta"][sid] = dict(url=url, label=label)
    data["groups"]["xai"] = dict(label="xAI", title="xAI Grok")
    normalize(data)
    add_models(data)
    add_top50_models(data)
    corrections(data)
    enrich_context_and_promotions(data)
    add_gemini4(data)
    add_terra61(data)
    add_kimi_k31_pro(data)
    add_gemini4_carbon(data)
    add_gemini4_hydrogen(data)
    add_muse_models(data)
    add_fable_52(data)
    add_mistral_large_4(data)
    add_qwen4_max(data)
    add_november20(data)
    add_ergo_1_0(data)
    review_december04_pre(data)
    apply_endpoints(data)
    gateway_ids(data)
    # Google moved all partner billing tables to Model Garden (29 Oct).
    # Keep Google's own models on the existing source and monitor partner prices separately.
    for key, model in data["models"].items():
        cell = model["platforms"]["gcloud"]
        if model["maker"] != "Google" and cell["status"] == "priced":
            cell.update(src="vertex_partner", url=data["source_meta"]["vertex_partner"]["url"])
            if cell.get("endpoints"):
                cell["endpoints"]["src"] = ["vertex_partner" if sid in ("vertex", "gcp_pricing") else sid
                                             for sid in cell["endpoints"]["src"]]
    finish_variants(data)
    review_october21(data)
    # Reviewed 26 Oct: the newly published Argon DBU rows already include 50% off.
    # Applies to Standard, Priority and their +10% residency tiers; Batch is DBU/hour.
    argon = data["models"]["google/gemini-4-argon"]["platforms"]["databricks"]
    if argon["status"] == "priced":
        for o in [argon, *argon.get("variants", [])]:
            promo(o, "2026-11-30", {f: round(o[f] * 2, 6) for f in RATE_FIELDS if f in o},
                  "Databricks Argon 50% promotion", o.get("label", argon["tier"]))
    check_cache_reads(data)
    review_november11(data)
    review_november18(data)
    review_december04_post(data)
    lifecycle_notices(data)
    # Highlights: neutral, dated facts re-checked against the v2 offers.
    # Plain strings always apply; {"text", "from", "until"} lines apply within their dates, and lines
    # with "models" only while one of those models is listed. The page computes the
    # "priced below Databricks" line from the rows it shows.
    data["insights"] = {
        "oss": [{"text": "Inkling, DeepSeek V4 Pro (0813) and Kimi K2.7 retire on Databricks on 30 Oct 2026. Replacement models appear in the row details.", "until": "2026-10-29"},
                {"text": "Inkling, DeepSeek V4 Pro (0813) and Kimi K2.7 retired on Databricks on 30 Oct 2026. Their rows list the replacements.", "from": "2026-10-30"},
                "Same model, same list price on Fireworks and the maker's own API. Azure's Fireworks-hosted GLM 5.3, GLM 5.3 Flash and DeepSeek V4.1 Flash cost +25%.",
                {"text": "GLM 5.3 reached Bedrock on 5 Oct 2026 at $1.68 / $5.28 (Global CRIS), 20% above Databricks and Z.ai ($1.40 / $4.40); access is for eligible enterprise customers.", "models": ["zai/glm-5.3"]},
                "Vertex lists GLM 5.2, DeepSeek V3.2 and Kimi K2.x; not GLM 5.3, DeepSeek V4 or Kimi K3. Bedrock does not list DeepSeek V4.",
                {"text": "DeepSeek V4 Flash (0731): $0.14 / $0.28 on Databricks vs $0.44 / $1.32 on Azure and $0.424 / $1.27 on Alibaba. Fireworks now sells it on dedicated GPUs only.", "models": ["deepseek/deepseek-v4-flash"]},
                {"text": "APAC residency: Bedrock in-region Tokyo is +20% on OSS; Databricks regional processing is +10% on ⌖ models.", "models": ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "google/gemma-3-12b", "qwen/qwen3-next-80b-instruct"]},
                "Hong Kong: Databricks serves Kimi K3, DeepSeek V4.1 Flash and GLM 5.x from Azure East Asia (cross-geo); Alibaba has a Hong Kong endpoint with Global scope (data stays in Hong Kong, inference may run elsewhere). Bedrock, Azure, Vertex and Fireworks have none.",
                {"text": "MiniMax M3, Mistral Medium 3.5 and Qwen3.8 27B are not on Databricks: MiniMax M3 is on Fireworks ($0.30 / $1.20) and Azure Data Zone, Mistral Medium 3.5 on Azure ($1.50 / $7.50), Qwen3.8 27B on Alibaba.", "models": ["minimax/minimax-m3", "mistral/mistral-medium-3.5", "qwen/qwen3.8-27b"]}],
        "anthropic": ["List-price parity on input and output: Databricks, Bedrock global, Vertex global and Microsoft Foundry all charge Anthropic's rates, including Sonnet 5.5 ($2 / $10). One difference: since 8 Oct 2026 Sonnet 5.5 cached input is $0.10 everywhere else but still $0.20 on Databricks.",
                      "Of the compared platforms, only Databricks offers the 2026 Claude models in Hong Kong (Azure East Asia, cross-geo routing). Bedrock, Vertex and Azure have no Hong Kong endpoint, and Anthropic's API does not serve Hong Kong.",
                      "Data residency costs +10% everywhere: Bedrock US / EU CRIS and in-region, Vertex US / EU multi-region, Azure US Data Zone, Databricks regional processing (⌖) and Anthropic's US-only inference.",
                      {"text": "APAC in-region Claude on Databricks: Opus 5.5 and Opus 4.8 in AWS Tokyo, Singapore and Sydney, Azure Japan East and Australia East, and GCP Singapore; Opus 5 in AWS Sydney and Azure Australia East. Bedrock: Opus 5 in Seoul, Sonnet 5 in Seoul and Singapore; Taipei only via global routing.", "models": ["anthropic/claude-opus-5.5", "anthropic/claude-opus-4.8", "anthropic/claude-opus-5", "anthropic/claude-sonnet-5"]},
                      "Vertex has no Taiwan or Hong Kong endpoint for the 2026 Claude models: only global and US / EU multi-region. Azure deploys Claude from US regions and Sweden Central."],
        "openai": ["List-price parity on Databricks, Azure Global Standard and Bedrock Global cross-region. Azure Data Zone is +10% in the US and +20% in the EU / APAC zones for GPT-6; Bedrock in-region / US CRIS is +10%.",
                   "APAC: GPT-6 and GPT-5.6 on Databricks reach APAC (including Azure Hong Kong) through cross-geo routing. Azure serves them from Singapore, Japan, Korea, Australia and India (Global Standard); Bedrock from Tokyo, Seoul and Singapore via global CRIS (GPT-6 Sol / Luna and GPT-5.6 also Taipei).",
                   "OpenAI's API does not serve Hong Kong (not a supported region); Taiwan is supported, through the global endpoint.",
                   "Bedrock sells GPT-6 and GPT-5.x (GPT-6 Sol / Luna since 22 Sep 2026) and charges a 30-minute cache write. GPT-5.5 there is in-region only, at +10%. Not on Vertex.",
                   {"text": "GPT-5.4 is $2.50 / $15 on Databricks and OpenAI; Bedrock sells it in-region only at $2.75 / $16.50 (+10%).", "models": ["openai/gpt-5.4"]},
                   "GPT-6.1 Sol: $2 / $10 with $0.10 cached input on Databricks, OpenAI, Bedrock Global and Azure Global Standard; long context (>272K) is $4 / $15.",
                   {"text": "GPT-5.6 Sol promo: OpenAI's promotional rates run until 30 Nov 2026; Databricks' table applies them through 21 Nov, then $5 / $30.", "until": "2026-11-21"},
                   {"text": "Databricks lists GPT-5.6 Sol at $5 / $30 since its promotion ended 21 Nov 2026; OpenAI's promotional rates run until 30 Nov.", "from": "2026-11-22"}],
        "google": [{"text": "Gemini 3.1 Pro: a 20% Databricks promotion matches Google's price through 31 Jan 2027; then Databricks lists $2.50 / $15.00 (+25%).", "until": "2027-01-31"},
                   {"text": "Gemini 3.1 Pro on Databricks lists at $2.50 / $15.00 since its promotion ended 31 Jan 2027: 25% above the Gemini API and Vertex.", "from": "2027-02-01"},
                   {"text": "The same 20% Databricks promotion covers Gemini 3.5 and 3.1 Flash-Lite to 31 Jan 2027, then $0.375 / $3.125 and $0.3125 / $1.875 (+25%).", "until": "2027-01-31", "models": ["google/gemini-3.5-flash-lite", "google/gemini-3.1-flash-lite"]},
                   {"text": "Flash intro pricing (50% off) ends 31 Dec 2026 everywhere, then $1.50 / $7.50.", "until": "2026-12-31"},
                   {"text": "Gemini 3.8 / 3.7 Flash list at $1.50 / $7.50 everywhere since intro pricing ended 31 Dec 2026.", "from": "2027-01-01"},
                   "Only Databricks, Vertex and the Gemini API sell Gemini; Bedrock, Azure and Alibaba do not.",
                   {"text": "Gemini 4 Carbon (arena #3) joined at Argon's rates: $2 / $10 with $0.10 cached input through 30 Nov 2026, then $4 / $20.", "models": ["google/gemini-4-carbon"]},
                   {"text": "Gemini 4 Hydrogen (arena #10) joined at $1.50 / $7.50 with $0.075 cached input (Priority $2.70 / $13.50, Batch $0.75 / $3.75); list rates, no promotion.", "models": ["google/gemini-4-hydrogen"]},
                   "Context storage is a separate charge on the Gemini API. Audio and image-output rates are outside this text-token comparison."],
        "other": ["Qwen3.8 Max, Qwen3.7 Max and Qwen3.7 Plus are sold on Alibaba Model Studio (Qwen3.8 Max also on Fireworks); none is on Databricks, Bedrock, Azure or Vertex.",
                  {"text": "Meta's Muse models sell only on Vertex: Muse Spark 1.3 $1.25 / $4.25, Muse Wonder 1.0 $4 / $20, Muse Ember 1.0 $0.10 / $0.50 up to 200K input and $0.30 / $1.50 above it.", "models": ["meta/muse-spark-1.3", "meta/muse-wonder", "meta/muse-ember"]},
                  "Model Studio's Global scope is below its International (Singapore) list; Qwen3.7 Plus also has limited-time daytime / night discounts."],
        "xai": ["Grok 4.7: xAI, Bedrock Global, Vertex and Databricks list $2 / $6, with $0.50 cached input.",
                {"text": "Grok 4.7 and 4.6 have Databricks promotional parity at $2 / $6 through 31 Jan 2027, then $2.50 / $7.50.", "until": "2027-01-31"},
                {"text": "Grok 4.7 and 4.6 on Databricks are $2.50 / $7.50 since the promotion ended 31 Jan 2027; xAI, Bedrock and Vertex stay at $2 / $6.", "from": "2027-02-01"},
                "Bedrock adds Global Priority ($3.50 / $10.50) and Flex ($1 / $3) tiers for Grok; xAI's own US endpoint and Bedrock US CRIS are +10%. Azure sells Grok 4.6 as Global Standard only."],
    }
    proven_log = data.pop("_proven", [])
    if proven_log:
        data["reviewed_at"] = max(data["reviewed_at"], max(line[:10] for line in proven_log))
    data["changes"] = proven_log[::-1] + [
        "2026-12-05: Added Amazon Ergo 1.0 (arena #41, open-weight 1.1T MoE, 1M context) on Amazon Bedrock ($1 / $3 Global CRIS, $0.03 cache read, $1.25 30m cache write; US CRIS +10%; Flex and Batch at the same rates). Marked Tencent #25 Hy4 as not sold with general access on compared platforms (Fireworks sells HY4 Flash, a separate smaller model). Updated Fireworks tiers (DeepSeek V4.1 Flash 1017 Ultra-fast cut 50% to $1.20 / $4.80 and out of Preview; added Flex on DeepSeek 1017, GLM 5.3 and GLM 5.3 Flash, Spot notes, and Kimi K3.1 Pro Ultra-fast Preview $5 / $25). Recorded Gemini 4 Argon's 15 Dec 2026 Gemini API auto-routing to Carbon and Inkling's 14 Dec 2026 Tinker retirement.",
        "2026-12-04: Fixed Databricks DBU parser for Gemini and Grok tables (broken since 20 Nov when table headers dropped the empty sub-column) and normalized Unity Gateway system.ai.* region lookups. Priced Gemini 4 Carbon ($5 / $25), Gemini 4 Hydrogen ($1.875 / $9.375) and Gemini 4 Neon ($3.75 / $18.75) on Databricks with Priority and ⌖ regional tiers; moved DeepSeek V4.1 Flash on Databricks to the live 1017 checkpoint ($0.30 / $1.20 Std, $0.525 / $2.10 Priority); added Kimi K3.1 Pro Priority ($3.50 / $17.50) and Grok 4.7 long-context tiers on Databricks. Priced GPT-6.2 Astra ($8 / $40), GPT-6.2 Sol ($2 / $10) and GPT-6.1 Terra ($1 / $5) on Azure Foundry from Retail Prices API meters, added Qwen4 Max on Fireworks ($1.50 / $4.50 Std, $1.875 / $5.625 Priority), updated GPT-5.6 Sol to its post-promo list rates ($5 / $30) on OpenAI and Databricks, removed deprecated Claude Opus 4.8 Fast mode, and marked Gemini 4 unavailable on Bedrock, Azure, Fireworks and Alibaba.",
        "2026-11-14: Added Gemini 4 Hydrogen (arena #10) from the Gemini API and Vertex pricing tables at list rates ($1.50 / $7.50 Standard, $2.70 / $13.50 Priority, $0.75 / $3.75 Batch, cache reads 5% of input; US / EU multi-region +10%; no promotion published). Databricks' catalog lists databricks-gemini-4-hydrogen pay-per-token with text input only; neither DBU table prices it (availability only). Databricks retires Gemini 3.6 Flash pay-per-token on 19 Nov 2026, redirecting calls to Gemini 3.8 Flash at identical prices. OpenAI moved its data-residency region and endpoint tables to a dedicated data-residency guide, which is now monitored directly; regional processing keeps its gpt-6-luna subset in Australia / India / Japan and the +10% residency uplift is unchanged. DeepSeek's speech, file-parsing/OCR and renamed web search tables are scoped out as separate per-request products.",
        "2026-11-13: Added Claude Fable 5.2 (arena #1) at $8 / $40 with $0.20 cache reads (2.5%), $10 / $16 cache writes, Batch $4 / $20 and Fast $16 / $80, from its own sources on every selling platform: the Claude API, Databricks (⌖ DBU table, Unity Gateway), Bedrock Global CRIS, Azure Foundry (CCU, East US / Switzerland North) and Vertex global, with US / EU residency +10% everywhere. Added Mistral Large 4 (arena #47) at $0.70 / $2.10 with $0.07 cached input from the maker API; Azure sells mistral-large-4-latest directly but publishes no per-token prices (availability only). Databricks lists databricks-gemini-4-carbon pay-per-token through Unity Gateway with no DBU rates (availability only).",
        "2026-11-11: Added Gemini 4 Carbon (arena #3) from the Gemini API and Vertex pricing tables at Argon's tier rates ($2 / $10 Standard, $3.60 / $18 Priority, $1 / $5 Batch, US / EU multi-region +10%; introductory rates through 30 Nov 2026, list rates double from 1 Dec). Added Meta's Muse Spark 1.3 ($1.25 / $4.25), Muse Wonder 1.0 ($4 / $20) and Muse Ember 1.0 ($0.10 / $0.50 to 200K input, $0.30 / $1.50 above) from Vertex partner pricing; no other compared platform sells them. Azure's Fireworks catalog added FW-Kimi-K3.1-Pro and FW-DeepSeek-V4.1-Flash-1017 pay-per-token without published prices (availability recorded, no rates copied); FW-MiniMax-M3 pay-per-token retires 24 Nov 2026. Databricks deprecates GLM 5.2 with retirement on 4 Feb 2027 (use GLM 5.3). GPT-6 Luna adds Australia / India / Japan regional processing. Anthropic's Fable 5.2 / Mythos 5.2 launch changes no tracked rate.",
        "2026-11-05: Added Kimi K3.1 Pro (arena #9, 'Kimi K3.1 Pro (Max)') from Fireworks serverless ($2 / $10, $0.20 cached input; Priority $3 / $15) and the Moonshot API ($2 / $10, $0.20 cached input, $2 / $4 cache writes; Highspeed $4 / $20; Batch 60%). Databricks hosts it pay-per-token in us-east-1 with no published DBU rates yet; Bedrock, Vertex, Azure and Alibaba do not sell it. GPT-5.6 Sol's maker promotional rates extend to 30 Nov 2026; Databricks' own promotion still ends 21 Nov.",
        "2026-10-09: The list follows arena.ai's Best WebDev (Code | Overall) top 50 instead of Best Overall (Agent), shown when a compared platform sells the model with general access. Added Claude Opus 4.7 and Opus 4.6 (Databricks, Bedrock, Vertex, Azure Foundry) and Qwen3.8 Flash (Alibaba Cloud; arena: Qwen3.8 Flash Next); Claude Haiku 5.5 is #30, with a 1M context billed at 5x over 100K prompt tokens on every platform and US-only inference on the Claude API.",
        "2026-10-09: GPT-6.1 Sol adds Ultrafast ($12 / $60, 6x Standard; US / EU residency +10%); Fast mode now supports EU residency for GPT-6.1 Sol, GPT-6 Sol and GPT-6 Luna; Bedrock adds GPT-6.1 Sol Ultrafast ($12 / $60 Global CRIS, $13.20 / $66 US CRIS and in-region) and AU CRIS (Sydney, Melbourne) for Claude Sonnet 5.5; Alibaba adds a US scope for Qwen3.8 Max in US (Virginia) ($2 / $6); Databricks prices Claude Haiku 5.5 ($0.10 / $0.50).",
        "2026-10-07: Databricks retires DeepSeek V4 Flash (0731) on 5 Nov 2026 (use V4.1 Flash); Opus 5.5 runs in-region in APAC on Databricks (AWS Tokyo / Singapore / Sydney, Azure Japan East / Australia East, GCP Singapore).",
        "2026-10-06: Databricks prices GPT-6.1 Sol ($2 / $10) and Grok 4.7 ($2 / $6 promotion); GLM 5.3 on Bedrock; Vertex retires Gemini 3.6 Flash (19 Nov 2026) and 3.7 Flash (28 Jan 2027); Bedrock US CRIS adds Canada / Calgary; Vertex lists no Singapore endpoint for Claude.",
        "2026-10-04: Row details became one card per platform: every endpoint and tier with input, output, cache read and cache write prices; regions by geography and processing level; Hong Kong and Taiwan; notes and IDs, reviewed for all 35 listed models.",
        "2026-10-04: Added missing tiers (Databricks Priority and ⌖ tiers, OpenAI Flex / Ultrafast, Anthropic fast mode and US-only inference, Bedrock / Vertex batch, xAI US endpoint, Alibaba Chinese mainland and off-peak). Azure now prices GPT-6.1 Sol, GPT-5.4, Claude Fable 5 and Opus 4.8; Inkling left Azure pay-per-token and gained a Thinking Machines API (beta).",
        "2026-10-04: Platforms appear in the order Databricks, maker API, Fireworks, Azure, AWS, Google, Alibaba. The daily check now verifies every offer and opens a review issue when a source changes.",
        "2026-10-03: Added the arena.ai Best Overall top-50 models that a compared platform hosts: Claude Fable 5, Claude Opus 4.8, GPT-5.4, Gemini 3.6 Flash, GLM 5.2, Qwen3.8 Max, Qwen3.7 Max, Qwen3.7 Plus, Qwen3.8 27B, MiniMax M3 and Mistral Medium 3.5.",
        "Added GPT-6.1 Sol, Claude Sonnet 5.5, Gemini 3.5 / 3.1 Flash-Lite, Grok 4.7 and Grok 4.6.",
        "Removed three discontinued Fireworks serverless prices; dedicated deployments are a separate state.",
        "Corrected Bedrock Kimi K3 Global / Regional Priority and cache-read / write tiers.",
        "Added Inkling retirement and replacement guidance; corrected GPT-6 Sol / Luna Mantle availability.",
        "2026-10-03: Δ compares each platform's cheapest standard price in any region (previously only matching processing scopes).",
        "2026-10-03: Promotion and retirement notices, highlights and post-promotion tier labels follow their dates.",
        "2026-10-03: Removed derived Batch / Flex cache rates and per-tier long-context rates that no source lists.",
    ]
    for key, m in data["models"].items():
        m["model_key"] = key
        for pl, c in m["platforms"].items():
            c.setdefault("model_id", None)
            c.setdefault("pricing_checked_at", None)
            c.setdefault("availability_checked_at", REVIEWED)
            c["url"] = c.get("url") or data["source_meta"].get(c.get("src"), {}).get("url")
            if c.get("model_id") and not c.get("model_id_checked_at"):
                c["model_id_checked_at"] = REVIEWED
    data["sources"] = sorted({s["url"] for s in data["source_meta"].values()})
    # Put new versions first within each family; keep the original curated OSS order.
    first = ["anthropic/claude-sonnet-5.5", "anthropic/claude-haiku-5.5", "openai/gpt-6.1-sol", "google/gemini-3.5-flash-lite", "google/gemini-3.1-flash-lite", "xai/grok-4.7", "xai/grok-4.6"]
    data["models"] = {k: data["models"][k] for k in first + [k for k in data["models"] if k not in first]}
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify the published v2 data is reproducible; write nothing.")
    args = parser.parse_args()
    data = build()
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    target = HERE.parent / "v2-data.json"
    if args.check:
        if not target.exists() or target.read_text() != text:
            raise SystemExit("v2-data.json differs from its reviewed source. Run build-data.py and review the diff.")
        print("v2-data.json matches the reviewed source.")
    else:
        target.write_text(text)
        count = sum(c["status"] == "priced" for m in data["models"].values() for c in m["platforms"].values())
        print(f"Wrote {target.name}: {len(data['models'])} models, {count} priced offers.")


if __name__ == "__main__":
    main()
