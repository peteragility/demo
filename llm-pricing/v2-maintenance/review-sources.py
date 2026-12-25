#!/usr/bin/env python3
"""Compare official source records against a reviewed baseline; never publish prices.

No dependencies, tokens, or provider API keys are needed. A changed document is a
review signal, not an instruction to copy a predecessor price into a new model.

For every model and platform, the records that mention the model are compared with the
reviewed baseline: unchanged sources move that offer's verified date to today (written to
v2-checks.json with --checks); changed ones are listed for review. Databricks DBU tables are
also compared number by number with the published prices.
Changed lines that name no model are compared too, and a low-risk change (no price, rate, limit,
date or region moved) is accepted into the baseline with --accept-low-risk.
Exit 0 = review completed (changes, if any, are in the report), 1 = more than half of the
sources failed. With --fail-on-change: 2 = something needs review (the issue is written).
"""
import argparse
import concurrent.futures
import datetime as dt
import difflib
import hashlib
import html
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("official", HERE / "official.py")
official = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(official)
_build_spec = importlib.util.spec_from_file_location("build_data", HERE / "build-data.py")
build_data = importlib.util.module_from_spec(_build_spec)
_build_spec.loader.exec_module(build_data)
Page, clean, NOTICE = official.Page, official.clean, official.NOTICE
ALERT_WINDOW = 30  # days before or after a dated event that it is listed in the report
DUE_WINDOW = 7     # days before or after a dated event that it needs an acknowledged review
STALE_DAYS = 2     # days without a successful read before a source is listed in the issue
HKT = ZoneInfo("Asia/Hong_Kong")  # run dates follow the page's audience
STAMP = re.compile(r"^(?:text|notice): Last updated \d{4}-\d{2}-\d{2}(?: UTC)?\.?$")


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def grouped(rows):
    """Rows that leave the first cell blank continue the row above (Vertex names each Claude model on its
    Input row only), so every row says what it prices."""
    out, group = [], ""
    for row in rows:
        if row and row[0]:
            group = row[0]
        elif row and group and any(row[1:]):
            row = [group] + row[1:]
        out.append(row)
    return out


AISTUDIO_BANNER = "aistudio.google.com/llms.txt"


def aistudio_markdown(text):
    """Google's Gemini API documentation pages now serve an AI Studio shell whose <pre> element
    carries the page as Markdown, with {% table %} bullet grids in place of the former HTML
    tables. Return that Markdown, or None when the page is still in the former format."""
    match = re.search(r"<pre[^>]*>(.*?)</pre>", text, re.S)
    if not match or AISTUDIO_BANNER not in match.group(1):
        return None
    return html.unescape(match.group(1))


def aistudio_records(body, kind):
    """Records from the AI Studio Markdown shell in the shape the former HTML pages produced:
    headings joined with " / " (the active tab title last), table bullets as cells with "---"
    as the row break, paragraphs and list items as text records."""
    headings, tab, records = {}, "", []
    table, row, cell, block = None, None, None, []
    html_table, label, last = None, "", ""

    def heading_text():
        parts = [headings[k] for k in sorted(headings)] + ([tab] if tab else [])
        return " / ".join(parts)

    def inline(text):
        # Badge labels carry the yes / no support marks; other directives drop, leaving their text.
        text = re.sub(r'\{%\s*badge label=(.*?) type="[^"]*"\s*/?%\}', r" \1 ", text)
        text = re.sub(r'\{%\s*badge type="(supported|not-supported)"[^%]*%\}', r" \1 ", text)
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
        return clean(re.sub(r"\{%[^%]*%\}", "", text).replace("**", ""))

    def emit_html_table():
        """Since 16 Dec 2026 the Gemini API pricing page embeds HTML <table> blocks in the shell where
        {% table %} bullet grids and tab titles used to be; a short line right before a table ("Standard",
        "Batch") names it as the tab title did."""
        nonlocal html_table, label
        rows = [[inline(re.sub(r"<[^>]+>", " ", part))
                 for part in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S)]
                for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", " ".join(html_table), re.S)]
        heading = heading_text() + (" / " + label if label else "")
        records.extend("table: " + packed({"heading": heading, "cells": r}) for r in grouped(rows))
        html_table, label = None, ""

    def emit_text(text):
        if kind == "text" and text:
            records.append(("product: " if video_section(heading_text()) else "text: ") + text)
        if len(text) >= 20 and NOTICE.search(text) and not video_section(heading_text()):
            records.append("notice: " + text)

    def flush_block():
        nonlocal block, last
        if block:
            last = inline(" ".join(block))
            emit_text(last)
        block = []

    def flush_cell():
        nonlocal cell
        if cell is not None and row is not None:
            row.append(inline(" ".join(cell)))
        cell = None

    def flush_row():
        nonlocal row
        flush_cell()
        if row is not None and table is not None and any(row):
            table.append(row)
        row = None

    for raw in body.splitlines():
        line = raw.strip()
        if table is not None:
            if line == "---":
                flush_row()
            elif re.fullmatch(r"\{%\s*/table\s*%\}", line):
                flush_row()
                records += ["table: " + packed({"heading": heading_text(), "cells": r}) for r in grouped(table)]
                table = None
            elif line.startswith("* "):
                flush_cell()
                row = row if row is not None else []
                cell = [line[2:]]
            elif line and cell is not None:
                cell.append(line)
            continue
        if html_table is not None:
            html_table.append(line)
            if "</table>" in line:
                emit_html_table()
            continue
        if line.startswith("<table"):
            # A tier name is a short line of its own directly above the table ("Standard", "Batch").
            candidate = " ".join(block) if block else last
            label = candidate if len(candidate) <= 24 and not re.search(r"[$\d.]", candidate) else ""
            flush_block()
            html_table = [line]
            if "</table>" in line:
                emit_html_table()
            continue
        if line.startswith("#"):
            flush_block()
            level = len(line) - len(line.lstrip("#"))
            text = re.sub(r"\s*\{#[^}]*\}$", "", inline(line[level:].strip()))  # the anchor id is not page text
            headings = {k: v for k, v in headings.items() if k < level}
            if text:
                headings[level] = text
        elif line.startswith(">"):
            continue  # the AI-agent banner quoting the llms.txt index
        elif re.fullmatch(r'\{%\s*tab title="([^"]*)"\s*%\}', line):
            flush_block()
            tab = re.fullmatch(r'\{%\s*tab title="([^"]*)"\s*%\}', line).group(1)
        elif re.fullmatch(r"\{%\s*/?tabs?\s*%\}", line):
            flush_block()
            tab = ""
        elif re.fullmatch(r"\{%\s*table[^%]*%\}", line):
            flush_block()
            table, row, cell = [], None, None
        elif re.fullmatch(r"\{%[^%]*%\}", line):
            continue
        elif line.startswith("* "):
            flush_block()
            block = [line[2:]]
        elif line:
            block = block if block else []
            block.append(line)
        else:
            flush_block()
    flush_block()
    if not records:
        raise ValueError("No meaningful records found; the source may need a parser update.")
    return sorted(set(records))


def html_records(text, kind):
    shell = aistudio_markdown(text)
    if shell is not None:
        return aistudio_records(shell, kind)
    page = Page()
    page.feed(text)
    visible = clean(" ".join(page.text))
    records = []
    if kind == "catalog":
        found_ep = re.findall(r"Endpoint name\s*:\s*(databricks-[a-z0-9-]+)", visible)
        found_ep += [official.dbx_endpoint(x) for x in re.findall(r"Model service name\s*:\s*(system\.ai\.[a-z0-9-]+)", visible)]
        records = ["endpoint: " + x for x in dict.fromkeys(found_ep)]
    elif kind == "text":
        # Documentation pages: every paragraph and list item, plus any tables.
        records = ["product: " + packed(dict(heading=h, text=x)) if video_section(h) else "text: " + x
                   for x, h in zip(page.paragraphs, page.paragraph_headings)]
        records += ["table: " + packed({"heading": t["heading"], "cells": row}) for t in page.tables for row in grouped(t["rows"])]
    elif kind == "aws-catalog":
        records = ["model-card: " + href.split("/")[-1].split("#")[0] for href in page.links if "model-card-openai-" in href]
    else:
        for table in page.tables:
            for row in grouped(table["rows"]):
                records.append("table: " + packed({"heading": table["heading"], "cells": row}))
    if kind == "card":
        # Model cards often render availability and prices as divs rather than tables.
        for pattern in [r"Serverless\s+(?:Not supported|Supported|Available)",
                        r"Pricing\s+Input\s+Tokens\s+\$[\d.,]+.{0,200}?Output\s+Tokens\s+\$[\d.,]+[^A-Za-z]{0,20}",
                        r"Input\s*\$[\d.,]+.{0,100}?Output\s*\$[\d.,]+"]:
            records.extend("capability/rate: " + clean(m.group(0)) for m in re.finditer(pattern, visible, re.I))
        # Capture the stable public model identity independently of menu formatting.
        for term in re.findall(r"(?:grok-\d[\w.-]*|deepseek-v[\w.-]+|kimi-k2p7-code)", visible, re.I):
            records.append("model-id: " + term)
    notices = page.notices if kind != "text" else [x for x, h in zip(page.paragraphs, page.paragraph_headings)
                                                  if NOTICE.search(x) and not video_section(h)]
    records.extend("notice: " + n for n in notices)
    records = [r for r in records if not STAMP.search(r)]
    if not records or (kind == "tables" and not page.tables):
        raise ValueError("No meaningful records found; the source may need a parser update.")
    return sorted(set(records))


def markdown_records(text):
    if text.lstrip().startswith("<!"):
        raise ValueError("Expected markdown; received an HTML response.")
    records = []
    heading = ""
    for line in text.splitlines():
        line = clean(line)
        if line.startswith("#"):
            heading = line.lstrip("# ")
        if line.startswith("|") and not re.fullmatch(r"[|\s:-]+", line):
            records.append("table: " + packed({"heading": heading, "cells": [clean(c) for c in line.strip("|").split("|")]}))
        elif (NOTICE.search(line) or re.search(r"\bcontext window\b", line, re.I)) and not line.startswith(("export ", "return ", "<")):
            records.append("notice: " + line)
        # Kimi publishes a JSX table in its official .md page.
        elif re.match(r'\["kimi-', line):
            records.append("model-price: " + line)
        # Lists such as supported countries and regions.
        elif re.match(r"[-*] \S", line):
            records.append("item: " + packed({"heading": heading, "text": line[2:]}))
    if not records:
        raise ValueError("No pricing records in the markdown response.")
    return sorted(set(records))


def toc_records(data):
    """Bedrock model cards listed in the user guide's table of contents."""
    found = set()
    def walk(node):
        if isinstance(node, dict):
            href = node.get("href") or ""
            if isinstance(href, str) and href.startswith("model-card-"):
                found.add("card: " + clean(str(node.get("title") or "")) + " | " + href)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(data)
    if len(found) < 20:
        raise ValueError("Too few model cards in the Bedrock table of contents.")
    return sorted(found)


def json_records(data):
    """One record per item of a JSON document (a list, or a dict's entries)."""
    items = data if isinstance(data, list) else [{"key": k, "value": v} for k, v in data.items()] if isinstance(data, dict) else []
    records = [packed(item) for item in items]
    if not records:
        raise ValueError("No records in the JSON document.")
    return sorted(set(records))


def aws_records(data):
    records = []
    products = data.get("products", {})
    for sku, terms in data.get("terms", {}).get("OnDemand", {}).items():
        attributes = products.get(sku, {}).get("attributes", {})
        for term in terms.values():
            for dimension in term.get("priceDimensions", {}).values():
                records.append(packed({"attributes": attributes, "unit": dimension.get("unit"),
                    "begin": dimension.get("beginRange"), "end": dimension.get("endRange"),
                    "price": dimension.get("pricePerUnit"), "description": dimension.get("description")}))
    if not records:
        raise ValueError("No AWS on-demand price dimensions returned.")
    return sorted(set(records))


def azure_records(data):
    items = data.get("Items", []) if isinstance(data, dict) else data
    records = []
    fields = ("productName", "skuName", "meterName", "armRegionName", "unitOfMeasure", "retailPrice", "currencyCode", "tierMinimumUnits")
    for item in items:
        if item.get("type") == "Consumption" and item.get("serviceName") == "Foundry Models":
            records.append(packed({k: item.get(k) for k in fields}))
    if not records:
        raise ValueError("No Azure Foundry consumption prices returned.")
    return sorted(set(records))


def read_url(address, attempts=4):
    """GET with retries for rate limits (429) and transient server errors."""
    for attempt in range(attempts):
        request = urllib.request.Request(address, headers={"User-Agent": "LLM-Pricing-Source-Review/2.0", "Accept": "application/json,text/html,text/plain,*/*"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                content = response.read(20 * 1024 * 1024 + 1)
                if len(content) > 20 * 1024 * 1024:
                    raise ValueError("Source exceeded the 20 MB review limit.")
                return content.decode("utf-8")
        except urllib.error.HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == attempts - 1:
                raise
            wait = int(error.headers.get("Retry-After") or 0) if error.headers else 0
            time.sleep(min(max(wait, 5 * 3 ** attempt), 60))
        except (urllib.error.URLError, TimeoutError):
            if attempt == attempts - 1:
                raise
            time.sleep(5 * 3 ** attempt)


def kimi_html_tables(text):
    """Read literal DocTable data from Kimi's HTML when its Markdown export loses tables.

    Decode JSON and literal strings only; never evaluate the publisher's JavaScript.
    Unknown component syntax or incomplete rows are failed reads.
    """
    tables = []
    segments = []
    opens = list(re.finditer(r"<script[^>]*>", text))
    for match, following in zip(opens, opens[1:] + [None]):
        end = text.find("</script>", match.end())
        limit = following.start() if following else len(text)
        if end < 0 or end > limit:
            # Mintlify's final script tag is never closed; it streams to the
            # end of the document, so treat the next script (or the document
            # end) as its boundary.
            end = limit
        segments.append(text[match.end():end])
    # The docs moved from Next.js to Mintlify, which ships the same literal
    # component data outside scripts, inside template elements.
    segments += re.findall(r"<template[^>]*>(.*?)</template>", text, re.S)
    for segment in segments:
        if "DocTable" not in segment or "rows:[" not in segment:
            continue
        if segment.startswith("self.__next_f.push("):
            payload = json.loads(segment[len("self.__next_f.push("):segment.rfind(")")])
            code = payload[1]
        else:
            code = segment
        for columns, rows in re.findall(r"DocTable,\{.*?columns:\[(.*?)\],rows:(\[\[.*?\]\])\}", code, re.S):
            columns = re.sub(r'_jsx\(Tooltip,\{tip:`[^`\\$]*`,children:`([^`\\$]+)`\}\)',
                             lambda m: "`" + m[1] + "`", columns)
            headers = re.findall(r"title:`([^`]+)`", columns)
            rows = re.sub(r'_jsx\(_components\.a,\{href:`/guide/[^`\\$]+`,children:`(kimi-[^`\\$]+)`\}\)',
                          lambda m: json.dumps(m[1]), rows)
            rows = re.sub(r'_jsxs\(_Fragment,\{children:\[`\$`,`(\d+(?:\.\d+)?)`\]\}\)',
                          lambda m: json.dumps("$" + m[1]), rows)
            rows = re.sub(r"`((?:(?!\$\{)[^`\\])*)`", lambda m: json.dumps(m[1]), rows)
            values = json.loads(rows)
            if not headers or not values or any(len(row) != len(headers) or
                    not all(isinstance(c, str) for c in row) for row in values):
                raise ValueError("Incomplete Kimi pricing table")
            tables.extend("| " + " | ".join(row) + " |" for row in [headers, *values])
    if not any("kimi-k3" in row and "$" in row for row in tables):
        raise ValueError("Kimi pricing table unavailable in Markdown and HTML")
    return "\n".join(tables)


def fetch(source):
    address = source["url"]
    if urllib.parse.urlparse(address).scheme != "https":
        raise ValueError("Official sources must use HTTPS.")
    items = []
    for _ in range(30):
        text = read_url(address)
        if source["id"] == "kimi-pricing" and not re.search(r'\["kimi-k3"', text):
            # The current Markdown exporter emits empty <tbody /> elements.
            # Preserve its billing notes and supplement them with official literal table data.
            text += "\n" + kimi_html_tables(read_url(address.removesuffix(".md")))
        if source["kind"] != "azure":
            return text
        page = json.loads(text)
        items.extend(page.get("Items", []))
        address = page.get("NextPageLink")
        if not address:
            return packed(items)
        if urllib.parse.urlparse(address).hostname != "prices.azure.com":
            raise ValueError("Unexpected Azure pagination host.")
        time.sleep(0.3)
    raise ValueError("Azure pagination limit reached; review incomplete.")


def collect_one(source, cache_dir=None):
    if cache_dir:
        text = (cache_dir / source["cache_file"]).read_text()
    else:
        text = fetch(source)
    kind = source["kind"]
    if kind == "json":
        records = json_records(json.loads(text))
    elif kind == "aws-toc":
        records = toc_records(json.loads(text))
    elif kind == "aws":
        records = aws_records(json.loads(text))
    elif kind == "azure":
        records = azure_records(json.loads(text))
    elif kind == "markdown":
        records = markdown_records(text)
    else:
        records = html_records(text, kind)
    # Standalone APIs billed per request do not price the modeled text-token offers.
    excluded = set(source.get("exclude_table_headings", []))
    records = [r for r in records if not (r.startswith("table: {") and
               json.loads(r[len("table: "):]).get("heading", "").strip(" \u200b") in excluded)]
    # A successful HTTP response can be a different documentation page (#25).
    # Require the configured pricing section before accepting any of its records.
    headings = {json.loads(r[len("table: "):]).get("heading", "").strip(" \u200b")
                for r in records if r.startswith("table: {")}
    missing = set(source.get("required_table_headings", [])) - headings
    if missing:
        raise ValueError("Required pricing table missing: " + ", ".join(sorted(missing)))
    if len(records) < source.get("minimum_records", 1):
        raise ValueError("Too few source records; verify the document and parser before treating it as current.")
    snapshot = dict(url=source["url"], kind=kind, digest=hashlib.sha256(packed(records).encode()).hexdigest(), records=records)
    if source.get("facts") == "dbx-prices":
        snapshot["facts"] = official.dbx_price_rows(text, 0.07)
    return snapshot


def alert_key(alert):
    return "|".join((alert["key"], alert["platform"], alert["event"], alert["date"]))


def time_alerts(data, today):
    """Dated events within ALERT_WINDOW days, plus every overdue tier verification date."""
    found = {}
    for key, model in data["models"].items():
        for platform, cell in model["platforms"].items():
            events = [("retirement", cell.get("retires_on")), ("promotion end", (cell.get("promotion") or {}).get("ends_on")),
                      ("tier rates verified through", cell.get("valid_through"))]
            for variant in cell.get("variants", []):
                events += [("tier promotion end", (variant.get("promotion") or {}).get("ends_on")),
                           ("tier rates verified through", variant.get("valid_through"))]
            for name, date in events:
                if not date:
                    continue
                days = (dt.date.fromisoformat(date) - today).days
                if -ALERT_WINDOW <= days <= ALERT_WINDOW or (name == "tier rates verified through" and days < 0):
                    alert = {"key": key, "model": model.get("name", key), "platform": platform, "event": name,
                             "date": date, "days": days, "state": "past" if days < 0 else "upcoming"}
                    found[alert_key(alert)] = alert
    return sorted(found.values(), key=lambda x: (x["date"], x["model"], x["platform"], x["event"]))


def due_alerts(alerts, acknowledged):
    """Unacknowledged events due soon; tier verification dates remain due however long overdue."""
    seen = set(acknowledged or [])
    return [a for a in alerts if (a["days"] <= DUE_WINDOW if needs_action(a) else abs(a["days"]) <= DUE_WINDOW)
            and alert_key(a) not in seen]


def needs_action(alert):
    """Retirements and promotions switch on their dates by themselves. A tier whose rates are verified only
    through a date shows "not verified" after it, until someone re-checks the rates."""
    return alert["event"] == "tier rates verified through"


def make_report(baseline, current, errors, data, today):
    changes = []
    for sid, snapshot in current.items():
        previous = baseline.get("sources", {}).get(sid)
        if previous and previous.get("digest") == snapshot["digest"]:
            continue
        before = previous.get("records", []) if previous else []
        after = snapshot["records"]
        changes.append(dict(source=sid, url=snapshot["url"], added=sorted(set(after) - set(before)),
                            removed=sorted(set(before) - set(after)),
                            diff="\n".join(difflib.unified_diff(before, after, fromfile="reviewed", tofile="current", lineterm=""))))
    for sid in baseline.get("sources", {}):
        if sid not in current and sid not in errors:
            errors[sid] = "Source missing from the current configuration."
    alerts = time_alerts(data, today)
    return dict(checked_at=today.isoformat(), baseline_checked_at=baseline.get("checked_at"),
                sources_checked=len(current), sources_failed=errors, changes=changes, lifecycle_alerts=alerts,
                lifecycle_due=due_alerts(alerts, baseline.get("acknowledged_lifecycle")),
                publication="Review only. No pricing dataset or original page was modified.")


# ---- Per-offer checks ------------------------------------------------------------------------

SIBLINGS = r"flash|flashx|fast|lite|mini|nano|pro|prime|max|plus|turbo|instant|codex|air|image|thinking|preview|embedding|vl|coder|tts|audio|live|realtime|robotics|computer-use|cyber|law|healthcare"


def name_families(models):
    """The first word of every model name. A short name ("3.1 Pro") preceded by one of them belongs
    to that family, not to the model whose family word was dropped."""
    return {official.norm(m.get("name") or "").split()[0] for m in models.values() if m.get("name")}


def model_regex(model, families=()):
    """Finds a model's own lines in a multi-model source: 'Claude Opus 5.5', 'claude-opus-5-5',
    'Opus 5.5' all match Opus 5.5; 'Opus 5.5 Pro' or 'GLM 5.3 Flash' do not match Opus 5.5 / GLM 5.3.
    'Kimi 3.1 Pro' does not match Gemini 3.1 Pro: a family word before the short name claims it."""
    sep = r"[\s._/-]*"
    def phrase(tokens, guard=""):
        parts = [re.escape(t).replace(r"\.", "[._ -]") for t in tokens]
        own = {t for t in tokens if re.fullmatch(SIBLINGS, t)}
        tail = "|".join(x for x in SIBLINGS.split("|") if x not in own)
        # A digit right after the version, directly or after one separator, is another version ("5.3", "5-3").
        # A sibling also excludes the named configurations joined by "for" ("GPT-6 Astra for Law").
        return r"(?<![a-z0-9])" + guard + sep.join(parts) + r"(?:[._ -]\d{4,8})?(?![a-z0-9])(?![._ -]?\d)(?!" + sep + r"(?:for" + sep + r")?(?:" + tail + r")\b)"
    tokens = official.norm(model.get("name") or "").split()
    # Allow optional whitespace between a multi-letter family prefix and its version ("Qwen4 Max" / "Qwen 4 Max").
    split_tokens = [p for t in tokens for p in re.sub(r"^([a-z]{2,})(\d)", r"\1 \2", t).split()]
    options = [phrase(split_tokens)] if split_tokens else []
    if len(tokens) > 2 and tokens[0] in ("claude", "gemini", "grok", "kimi"):
        # The family word may be dropped ("Opus 5.5"), but another family's word in front of the
        # short name — any tracked model's, or this one's — means the line is that family's own.
        guard = "".join("(?<!%s%s)" % (word, mark) for word in sorted({*families, tokens[0]}) for mark in " ._/-")
        options.append(phrase(tokens[1:], guard))
    if len(tokens) >= 2 and tokens[0] == "gpt" and re.match(r"^\d", tokens[1]):
        # Azure Retail Prices splits "Azure OpenAI GPT6" (productName) from "6.2-astra …" / "61 terra …"
        # (skuName), sometimes omitting the decimal point ("61 terra", "56sol"). Match that JSON record format
        # only when preceded by "azure openai gpt" so non-Azure text cannot false-match.
        ver = tokens[1]
        ver_rx = "(?:" + re.escape(ver).replace(r"\.", "[._ -]") + ("|" + re.escape(ver.replace(".", "")) if "." in ver else "") + ")"
        own = {t for t in tokens if re.fullmatch(SIBLINGS, t)}
        tail = "|".join(x for x in SIBLINGS.split("|") if x not in own)
        if len(tokens) >= 3:
            rest = sep.join(re.escape(t).replace(r"\.", "[._ -]") for t in tokens[2:])
            sku = ver_rx + sep + rest + r"(?![a-z0-9])(?![._ -]?\d)(?!" + sep + r"(?:for" + sep + r")?(?:" + tail + r")\b)"
        else:
            sku = ver_rx + r"(?![a-z0-9])(?![._ -]?\d)(?!" + sep + r"(?:for" + sep + r")?(?:" + tail + r")\b)"
        options.append(r'azure openai gpt\d+.*?"skuname":"' + sku)
    return re.compile("|".join(options)) if options else None


def relevant(records, rx):
    if not rx:
        return list(records)
    return [r for r in records if rx.search(official.norm(r))]


def close(a, b):
    return abs(a - b) <= 0.0006 + 0.0003 * abs(b)


# Databricks DBU-table row names that differ from the page's model name.
DBX_TABLE_NAMES = {
    "qwen/qwen3-next-80b-instruct": "Qwen 3 80B Instruct",
    "deepseek/deepseek-v4.1-flash": "DeepSeek V4.1 Flash (1214)",
    # From 23 Dec 2026 the table lists Helium in Hydrogen's row; the page calls the model "Gemini Helium".
    "google/gemini-helium": "Gemini 4 Hydrogen, 4 Helium",
}


def dbx_row(facts, key, model):
    """The DBU-table row that belongs to a model. An explicit mapping pins the row by its full label: a dated
    checkpoint is a separate offer from its predecessor, whose row must not price it (DeepSeek V4.1 Flash has
    followed the 1214 checkpoint since 18 Dec 2026 while the table still lists only 1017 and 1017 Fast).
    Without a mapping the row is found by the model's own names."""
    pinned = DBX_TABLE_NAMES.get(key)
    if pinned:
        want = official.norm(pinned)
        return next((r for name, r in facts.items() if name == want or official.norm(r.get("label", "")) == want), None)
    return next((r for name, r in facts.items() if official.compact(name) in dbx_model_names(model)), None)


def dbx_model_names(model):
    """The model's own loose names, for rows that hang off them (a Fast endpoint's own DBU row)."""
    return {official.compact(n) for n in (model.get("name"), model.get("short")) if n}


def dbx_rate(value):
    """A USD rate read from a DBU table, at the precision Databricks publishes (1.429 DBU x $0.07 = $0.10)."""
    for digits in range(2, 7):
        if abs(round(value, digits) - value) <= max(0.00005, value * 0.0005):
            return round(value, digits)
    return round(value, 6)


def dbx_check(data, facts, today, complete=True):
    """Databricks prices that no longer match its DBU tables (USD at $0.07 / DBU), per model as (finding, edit)
    pairs: edit is the rate change the table proves, or None when a person has to decide.

    A table value matches the price shown today or the published post-promotion price.
    """
    issues = {}
    resolve = lambda o: {k: v for k, v in o.items() if k in ("in", "out", "cache_read", "cache_write", "cache_write_1h")}
    edit = lambda offer, field, old, new: dict(offer=offer, field=field, old=old, new=dbx_rate(new))
    def check_offer(offer, table, path, label, long_label):
        promo = offer.get("promotion") or {}
        after = promo.get("after") or {}
        shown = after if promo and today.isoformat() > promo["ends_on"] else offer
        bands = [(path, label, offer, shown, after,
                  table.get("") or table.get("short context") or table.get("text tokens") or {}),
                 (path + "/long_context", long_label, offer.get("long_context") or {},
                  shown.get("long_context") or {}, after.get("long_context") or {}, table.get("long context") or {})]
        found = []
        for target, name, rates, current, future, published in bands:
            current, future = resolve(current), resolve(future)
            for field, value in published.items():
                options = [o[field] for o in (current, future) if field in o]
                if not any(close(value, o) for o in options):
                    finding = f"{name} {field}: table ${value:g}, " + (f"page ${options[0]:g}" if options else "page has none")
                    found.append((finding, edit(target, field, rates[field], value) if field in rates and not promo else None))
            if complete:
                for field in sorted((current.keys() | future.keys()) - published.keys()):
                    found.append((f"{name} {field}: page has a rate but the table has none", None))
        return found
    for key, model in data["models"].items():
        cell = model["platforms"]["databricks"]
        row = dbx_row(facts, key, model)
        if cell.get("status") == "unverified" and cell.get("available") and row:
            std = row.get("standard", {})
            short = std.get("") or std.get("short context") or std.get("text tokens") or {}
            if "in" in short and "out" in short:
                p = row.get("priority", {})
                p = p.get("") or p.get("short context") or {}
                issues[key] = [(f"now priced in the DBU table: ${short['in']:g} / ${short['out']:g} (list, before any promotion)",
                                dict(offer="new", field="offer", old=0, new=0, rates={f: dbx_rate(v) for f, v in short.items()},
                                     priority={f: dbx_rate(v) for f, v in p.items()} or None, regional=row["regional"]))]
            continue
        if cell.get("status") != "priced" or (cell.get("retires_on") and today.isoformat() >= cell["retires_on"]):
            continue
        found = []
        if not row:
            if complete:  # only when every DBU table was read
                issues[key] = [("not found in the Databricks DBU tables", None)]
            continue
        found += check_offer(cell, row.get("standard", {}), "base", "standard", "long-context")
        variants = cell.get("variants", [])
        # A Fast endpoint (tier_label "Fast") is a separate offer with its own DBU row, checked below; it is not the Priority tier.
        priority = [v for v in variants if v.get("service_tier") == "priority" and v.get("comparison_scope") != "regional"
                    and v.get("tier_label") != "Fast"]
        if row.get("priority") and not priority:
            found.append(("Priority tier listed in the table but missing on the page", None))
        elif priority and not row.get("priority"):
            found.append(("Priority tier on the page but not in the table", None))
        elif priority:
            v = priority[0]
            found += check_offer(v, row["priority"], "variant:" + v["label"], "Priority", "Priority long-context")
        fast = [v for v in variants if v.get("tier_label") == "Fast"]
        if fast:
            # A Fast endpoint has its own DBU row ("DeepSeek V4.1 Flash (1017) Fast").
            fast_row = next((r for name, r in facts.items() if official.compact(name) in {n + "fast" for n in dbx_model_names(model)}), None)
            if not fast_row:
                if complete:
                    found.append(("Fast tier on the page but not in the table", None))
            else:
                found += check_offer(fast[0], fast_row.get("standard", {}), "variant:" + fast[0]["label"], "Fast", "Fast long-context")
        regional = any(v.get("comparison_scope") == "regional" for v in variants)
        if row["regional"] != regional:
            found.append(("regional processing (⌖) " + ("listed in the table but missing on the page" if row["regional"] else "on the page but not in the table"), None))
        if found:
            issues[key] = found
    return issues


def dbx_coverage(data, current, facts, complete, previous=None):
    """Compare current official listings with the dataset, independently of source diffs and availability flags.
    Exact endpoint names are candidates only: a live catalog or pay-per-token region row must name them.
    This audit reports gaps; it never supplies a new offer or changes prices."""
    endpoints = {}
    for sid, snapshot in current.items():
        found = set()
        if sid == "dbx-models":
            found = {r.removeprefix("endpoint: ") for r in snapshot["records"] if r.startswith("endpoint: ")}
        elif sid.startswith("dbx-region-"):
            for record in snapshot["records"]:
                if not record.startswith("table: {"):
                    continue
                cells = json.loads(record[len("table: "):]).get("cells", [])
                # The second column is pay-per-token; batch/provisioned columns do not establish it.
                regions = official.AZURE if sid.endswith("azure") else official.GCP if sid.endswith("gcp") else official.AWS
                if len(cells) >= 2 and cells[0] in regions:
                    found.update(official.dbx_endpoint(n) for n in re.findall(official.DBX_NAME, cells[1]))
        for endpoint in found:
            endpoints.setdefault(endpoint, []).append(dict(id=sid, url=snapshot["url"]))
    findings = {}
    for key, model in data["models"].items():
        cell = model["platforms"].get("databricks", {})
        if cell.get("status") == "priced":
            continue  # Existing priced offers already pass the number-by-number DBU check.
        candidates = {"databricks-" + re.sub(r"[^a-z0-9]+", "-", n.lower()).strip("-")
                      for n in (model.get("name"), model.get("short")) if n}
        if cell.get("model_id"):
            candidates.add(official.dbx_endpoint(cell["model_id"]))
        matches = sorted(candidates & endpoints.keys())
        row = dbx_row(facts, key, model)
        canon_id = official.dbx_endpoint(cell["model_id"]) if cell.get("model_id") else None
        missing = matches and (not cell.get("available") or canon_id not in matches)
        if not missing and not row:
            continue
        sources = {source["id"]: source for endpoint in matches for source in endpoints[endpoint]}
        if row:
            sources.update({sid: dict(id=sid, url=snapshot["url"]) for sid, snapshot in current.items()
                            if sid in ("dbx-proprietary", "dbx-oss")})
        findings[key] = dict(model=key, name=model.get("name", key), endpoints=matches,
                             reason="official listing is missing from dataset availability" if missing else "published DBU pricing is not priced in the dataset",
                             pricing="published" if row else "not published in checked DBU tables" if complete else "unverified: DBU source unreadable",
                             sources=list(sources.values()))
    # A transient failed read cannot erase an unresolved finding from the preceding run.
    for old in (previous or {}).get("databricks_coverage", []):
        key = old["model"]
        cell = data["models"].get(key, {}).get("platforms", {}).get("databricks", {})
        if key not in findings and cell and cell.get("status") != "priced" and any(s["id"] not in current for s in old["sources"]):
            findings[key] = dict(old, unchecked=True)
    return [findings[key] for key in sorted(findings)]


def coverage_markdown(findings):
    if not findings:
        return []
    lines = ["## Databricks catalog / pricing gaps in the dataset", "",
             "Current official listings are compared with the dataset on every run, even when the reviewed baseline is unchanged. "
             "Availability and pricing are separate; no prices are inferred. Resolve the dataset gap to clear this finding.", ""]
    for item in findings:
        links = ", ".join(f"[{s['id']}]({s['url']})" for s in item["sources"])
        lines.append(f"- **{item['name']}**: {item['reason']}; endpoints: {', '.join(item['endpoints']) or 'not confirmed'}; "
                     f"pricing: {item['pricing']}" + ("; previous finding retained because a source could not be read" if item.get("unchecked") else "") + f". {links}")
    return lines + [""]


def dbx_availability(text):
    """A DBU-table finding about newly added models or tiers Databricks sells, not about a rate or
    disappearing rows: quiet. "not found" is intentionally NOT quiet so a table-format change that
    drops models always surfaces for review."""
    return text.startswith(("now priced", "Priority tier", "regional processing"))


def dbx_fact_issues(data, facts, today, complete=True):
    """dbx_check's findings, as text."""
    return {key: [text for text, _ in found] for key, found in dbx_check(data, facts, today, complete).items()}


def dbx_edits(data, facts, today, complete=True):
    """Rate edits the DBU tables prove, for models whose every finding is a plain rate difference."""
    return {key: [e for _, e in found] for key, found in dbx_check(data, facts, today, complete).items() if all(e for _, e in found)}


# ---- Structured price feeds (Bedrock, Azure) checked number by number -------------------------------

FEED_FIELDS = {"in": "input", "out": "output", "cache_read": "cache read"}
# Bedrock feed rows that are not the base (Global CRIS, Standard, short context) rate.
BEDROCK_NOT_BASE = {"long", "ctx", "batch", "flex", "priority", "reserved", "ultra", "ultrafast", "fast", "latency",
                    "provisioned", "write", "1h", "5m", "30m"}
# Azure SKU words that are not the base (Global Standard, short context) meter.
AZURE_NOT_BASE = {"batch", "flex", "fl", "pp", "dz", "12hr", "wr", "loco", "longco", "ultra", "ultrafast", "fast",
                  "priority", "regnl", "ft", "dev", "train", "training", "hosting"}


def feed_name(name):
    """A model name as both a dataset row and a price-feed row spell it: 'OpenAI GPT-5.6 Sol' = 'GPT-5.6 Sol',
    'xai.grok-4.6' = 'Grok 4.6'. A different model ('GPT-Daybreak-5.6-Sol') keeps a different key."""
    text = re.sub(r"^(?:openai|anthropic|amazon|xai)[\s.:]+", "", official.norm(name or ""))
    return re.sub(r"[^a-z0-9]+", "", text)


def bedrock_feed_rates(records):
    """{feed_name: {field: {usd, ...}}} for the Global CRIS Standard rows of the AWS price feeds."""
    out = {}
    for record in records:
        if not record.startswith("{"):
            continue
        row = json.loads(record)
        model = (row.get("attributes") or {}).get("model")
        price = (row.get("price") or {}).get("USD")
        if not model or price is None:
            continue
        words = set(re.findall(r"[a-z0-9]+", official.norm(row.get("description") or "")))
        if not {"global", "standard"} <= words or words & BEDROCK_NOT_BASE:
            continue
        if "cache" in words:
            field = "cache_read" if "read" in words else None
        else:
            field = "in" if "input" in words and "output" not in words else "out" if "output" in words and "input" not in words else None
        if not field:
            continue
        usd = float(price) * (1000 if "1k" in (row.get("unit") or "").lower() else 1)
        out.setdefault(feed_name(model), {}).setdefault(field, set()).add(round(usd, 6))
    return out


def azure_feed_rates(records):
    """{field: {usd, ...}} for one model's Azure OpenAI Global Standard, short-context meters."""
    out = {}
    for record in records:
        if not record.startswith("{"):
            continue
        row = json.loads(record)
        if not (row.get("productName") or "").startswith("Azure OpenAI") or row.get("retailPrice") is None:
            continue
        words = set(re.findall(r"[a-z0-9]+", (row.get("skuName") or "").lower()))
        if not {"std", "gl"} <= words or words & AZURE_NOT_BASE:
            continue
        field = "cache_read" if {"cd", "inp"} <= words else "in" if "inp" in words else "out" if "opt" in words else None
        if not field:
            continue
        usd = float(row["retailPrice"]) * (1000 if (row.get("unitOfMeasure") or "").lower().startswith("1k") else 1)
        out.setdefault(field, set()).add(round(usd, 6))
    return out


def feed_check(data, current, today):
    """Bedrock and Azure base prices that no longer match the platforms' own price feeds, as
    {"model|platform": [finding, ...]}. Only an unambiguous feed row for a globally scoped base offer is
    compared; a model the feed does not list, or lists twice at different rates, is skipped."""
    families = name_families(data["models"])
    bedrock = {}
    for sid in ("aws-marketplace", "aws-prices"):
        for key, fields in bedrock_feed_rates((current.get(sid) or {}).get("records", [])).items():
            for field, values in fields.items():
                bedrock.setdefault(key, {}).setdefault(field, set()).update(values)
    azure_records = (current.get("azure-prices") or {}).get("records", [])
    issues = {}
    for key, model in data["models"].items():
        for pl in ("bedrock", "azure_foundry"):
            cell = model["platforms"].get(pl) or {}
            if cell.get("status") != "priced" or cell.get("comparison_scope") != "global":
                continue
            if cell.get("retires_on") and today.isoformat() >= cell["retires_on"]:
                continue
            if pl == "bedrock":
                feed = bedrock.get(feed_name(model.get("name")), {})
            elif key.startswith("openai/gpt-") and "oss" not in key:
                feed = azure_feed_rates(relevant(azure_records, model_regex(model, families)))
            else:
                continue
            promo = cell.get("promotion") or {}
            after = promo.get("after") or {}
            found = []
            for field, label in FEED_FIELDS.items():
                values = feed.get(field) or set()
                if len(values) != 1 or cell.get(field) is None:
                    continue
                value = next(iter(values))
                if not any(close(value, o) for o in (cell[field], after.get(field)) if o is not None):
                    found.append(f"{label} ${value:g} in the price feed, ${cell[field]:g} on the page")
            if found:
                issues[key + "|" + pl] = found
    return issues


# ---- New models on compared platforms, before Arena ranks them --------------------------------------

LAUNCH_SOURCES = {"catalog", "aws-toc"}  # Databricks' supported-models catalog, Bedrock's model-card index
LAUNCH_SKIP = re.compile(r"embed|rerank|image|video|vision|speech|tts|whisper|transcri|audio|realtime|guard|safeguard|"
                         r"ocr|moderation|\bbge\b|\bgte\b|stable|titan|canvas|reel|sonic|marengo|pegasus|license|faq|coding tools")


def launch_name(record):
    """'endpoint: databricks-gpt-6-3-astra' -> 'gpt-6-3-astra'; 'card: GPT-6.3 Astra | model-card-...' -> 'GPT-6.3 Astra'."""
    if record.startswith("endpoint: "):
        return re.sub(r"^(?:databricks-|system\.ai\.)", "", record[len("endpoint: "):])
    if record.startswith("card: "):
        return record[len("card: "):].split(" | ")[0]
    return None


def launch_candidates(data, config, baseline, current):
    """Models from a tracked family (GPT, Claude, Gemini, Kimi…) that Databricks' catalog or Bedrock's model-card
    index added since the reviewed baseline and the page does not track yet. They need prices in catalog.json
    before Arena ranks them; recording the reviewed baseline dismisses one the page does not need."""
    words = lambda name: re.findall(r"[a-z]+", official.norm(name))
    families = {w[0] for m in data["models"].values() if (w := words(m.get("name") or ""))}
    families -= {"amazon"}  # Amazon's own Nova / Titan lines are not compared here; Ergo is matched by name
    known = name_families(data["models"])
    rxs = [rx for rx in (model_regex(m, known) for m in data["models"].values()) if rx]
    ids = {official.dbx_endpoint(c["model_id"]) for m in data["models"].values()
           for c in m["platforms"].values() if c.get("model_id")}
    found = []
    for source in config:
        sid = source["id"]
        if source.get("kind") not in LAUNCH_SOURCES or sid not in current:
            continue
        reviewed = (baseline.get("sources", {}).get(sid) or {}).get("records")
        if reviewed is None:
            continue
        for record in sorted(set(current[sid]["records"]) - set(reviewed)):
            name = launch_name(record)
            if not name or LAUNCH_SKIP.search(name.lower()):
                continue
            first = words(name)[:1]
            text = official.norm(name)
            if not first or first[0] not in families or any(rx.search(text) for rx in rxs):
                continue
            if record.startswith("endpoint: ") and record[len("endpoint: "):] in ids:
                continue
            found.append(dict(source=sid, url=current[sid]["url"], record=record, name=name, risk="high",
                              added_all=[record], removed_all=[]))
    return found


def cell_sources(cell, meta_index):
    ids = {cell.get("src"), cell.get("model_id_source"), cell.get("retirement_src")}
    ids |= set((cell.get("endpoints") or {}).get("src", []))
    return sorted({sid for meta in ids if meta for sid in meta_index.get(meta, [])})


PRICE = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?|\d+(?:\.\d+)?\s?%|\d+(?:\.\d+)?\s?[x×](?![a-z])|(?<![\w.])\d+\.\d+(?![\w.])")
LIMIT = re.compile(r"(?<![\w.$])\d+(?:\.\d+)?\s?[km](?![a-z])")  # context limits and thresholds: 272k, 1m
TOKEN_COUNT = re.compile(r"\b\d[\d,]*(?:\.\d+)?[- ]+(?:(?:input|output)[- ]+)?tokens?\b", re.I)
MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
# Dates, but not those inside identifiers such as a beta header compact-2026-09-04.
DATE = re.compile(rf"\b{MONTH}\s+\d{{1,2}},?\s+\d{{4}}|\b\d{{1,2}}\s+{MONTH}\s+\d{{4}}|(?<![\w-])\d{{4}}-\d{{2}}-\d{{2}}(?![\w-])|"
                  rf"(?<![\w/])\d{{1,2}}/\d{{1,2}}/\d{{2,4}}(?![\w/])|\b{MONTH}\s+\d{{4}}\b", re.I)
# Region codes and names the page maps (AWS, Azure, Google Cloud), plus Hong Kong and Taiwan.
PLACE = re.compile(r"(?<![\w-])(?:" + "|".join(sorted({re.escape(official.norm(x)) for table in (official.AWS, official.AZURE, official.GCP)
                                                         for code, (_, place) in table.items() for x in (code, place)} | {"hong kong", "taiwan", "taipei"},
                                                        key=len, reverse=True)) + r")(?![\w-])")
# A model the dataset does not track ("Llama 3.3 70B", "Claude Opus 4.7", "Mistral Large 4", "o3").
OTHER_MODEL = re.compile(r"(?<![\w-])(?:(?:claude|opus|sonnet|haiku|fable|mythos|gpt|codex|gemini|gemma|imagen|veo|lyria|chirp|llama|mistral|mixtral|"
                         r"ministral|magistral|codestral|devstral|pixtral|voxtral|qwen|qwq|deepseek|kimi|glm|grok|nova|titan|jamba|phi|minimax|nemotron|"
                         r"granite|olmo|ernie|hunyuan|whisper|dall e|sora|flux|cohere|command|palmyra|marengo|pegasus|seedream|seedance|wan)"
                         r"(?:[\s._-]+[a-z]+){0,2}[\s._-]*v?\d+(?:\.\d+)*|o\d\b|happyhorse\b|pixverse\b|gemini[\s-]+omni[\s-]+flash[\s-]+preview\b|muse[\s-]+spark[\s-]+open\b|gpt[\s-]+(?:live[\s-]+transcribe|realtime)\b|qwen[\s-]?(?:max|plus|flash|turbo|long|coder|omni|vl|mt|math|doc|audio)\b)")
# Documents whose lines that name no model (a residency multiplier, a batch discount, a region list) can
# apply to every model they cover; structured price lists and model indexes have one line per model.
DOCUMENT_KINDS = {"tables", "text", "markdown", "card"}


def rate_text(text):
    # In a cache-write label, m means minutes; elsewhere it can mean million tokens.
    text = re.sub(r"(\$\s?\d[\d,]*(?:\.\d+)?)\s+usd\b", r"\1", official.norm(text))
    # Currency display precision does not change a rate. Keep the dollar sign,
    # significant digits, units and table columns for the assignment checks.
    text = re.sub(r"\$\s?\d[\d,]*\.\d+", lambda m: m.group().rstrip("0").rstrip("."), text)
    text = re.sub(r"\b(\d+(?:\.\d+)?)\s+percent\b", r"\1%", text)
    # These are throughput quotas, not billable input/output rates. Keep context
    # limits and any prices elsewhere in the same line under normal review.
    text = re.sub(r"\b(?:(?:input|output)\s+)?(?:tpm|qpm)\s*:\s*\d[\d,]*", "throughput quota", text)
    text = re.sub(r"\bthe burndown rate for [a-z0-9 ._-]+ on the bedrock runtime endpoint is \d+(?:\.\d+)?x for output tokens "
                  r"\(1 output token consumes \d+ tokens from your quotas\)\.", "quota accounting", text)
    return re.sub(r"\b(\d+)\s?m\b(?=\s+cache write)", r"\1 minute", text)


def risk_tokens(line, rx):
    """What a wording-only change keeps: prices, rates, multipliers, context limits and dates, plus the places a
    line names with any short marks beside them (a Bedrock region row: "us-east-1 (N. Virginia) | no | yes")."""
    text = rate_text(line)
    # A dated checkpoint still belongs to its model family, but is not interchangeable
    # with that family's previous checkpoint even when its API alias and prices stay put.
    versions = {"version:" + re.sub(r"[\s._/-]+", "-", m.group())
                for m in rx.finditer(text) if re.search(r"[._ -]\d{4,8}$", m.group())} if rx else set()
    if rx:
        text = rx.sub(" ", text)
    text = OTHER_MODEL.sub(" ", text)  # another model's version number is not a price
    tokens = versions | {"price:" + re.sub(r"[\s,]", "", t) for t in PRICE.findall(text) + LIMIT.findall(text)}
    tokens |= {"price:token-count:" + re.sub(r"[\s,-]", "", t) for t in TOKEN_COUNT.findall(text)}
    tokens |= {"price:context-length:" + n.replace(",", "") for n in re.findall(r"\bcontext length:\s*(\d[\d,]*)", text)}
    tokens |= {"price:cache-duration:" + n for n in re.findall(r"\b(\d+)[ -]minutes?\b", text)}
    prices = []
    for token in PRICE.findall(text):
        token = re.sub(r"[\s,]", "", token)
        if not prices or prices[-1] != token:
            prices.append(token)
    if prices:
        tokens.add("price:sequence:" + packed(prices))
    # Preserve the assignment, not just the set of values. A table can swap input/output
    # or two tiers without introducing a new number. Ambiguous price-row renames need review.
    if line.startswith("table: {"):
        row = json.loads(line[len("table: "):])
        cells = [rate_text(c) for c in row.get("cells", [])]
        # Endpoint IDs also contain decimal model versions; those are not numeric rates.
        values = [PRICE.findall(OTHER_MODEL.sub(" ", rx.sub(" ", c) if rx else c)) for c in cells]
        prices = [(i, value) for i, value in enumerate(values) if value]
        if prices:
            identity = [official.norm(row.get("heading", "")), [PRICE.sub("#", c) for c in cells]]
            tokens.add("price:assignment:" + packed([identity, prices]))
        elif (cells[:1] != ["capabilities"] and not official.norm(row.get("heading", "")).endswith("/ capabilities and features")
              and any(field_of(c) and not NON_RATE_COLUMN.search(c) for c in cells)):
            # Moving or renaming a rate column changes the meaning of unchanged data rows.
            tokens.add("price:columns:" + packed([official.norm(row.get("heading", "")), cells]))
    elif line.startswith("{"):
        # Structured price feeds may encode whole-dollar rates as JSON integers. Include
        # their field names, meter/tier and units so reassignments cannot pass as wording.
        # On AWS price feeds, exclude pure prose description wording when attributes, price,
        # unit and tier bounds are identical (numbers/dates in description are still tokenized above).
        record = json.loads(line)
        if any(k in record for k in ("retailPrice", "price", "input", "output", "cached_input")):
            key_record = {k: v for k, v in record.items() if k != "description"} if ("attributes" in record and "price" in record) else record
            tokens.add("price:assignment:" + packed(key_record))
    tokens |= {"date:" + d.lower() for d in DATE.findall(line)}
    places = sorted(set(PLACE.findall(text)))
    if places:
        tokens |= {"place:" + p for p in places}
        cells = json.loads(line[len("table: "):]).get("cells", []) if line.startswith("table: {") else []
        marks = [c.lower() for c in cells if isinstance(c, str) and c and len(c) <= 16 and not PRICE.search(c)]
        if marks:
            tokens.add("place:" + "/".join(places) + " = " + " | ".join(marks))
    return tokens


def compare(removed, added, rx):
    """("low" | "high", reason) for changed lines: high when they differ in a price, rate, multiplier, context
    limit, date, or region and its marks. Structured rows retain the column/tier assignment;
    unstructured notices retain their numeric values."""
    old = set().union(*(risk_tokens(r, rx) for r in removed))
    new = set().union(*(risk_tokens(r, rx) for r in added))
    moved = {t.split(":", 1)[0] for t in old ^ new}
    if not moved:
        return "low", "wording or layout only; no price, rate, limit, date or region changed"
    what = [text for kind, text in (("version", "a model checkpoint/version"), ("price", "a price, rate, multiplier or context limit"), ("date", "a date"),
                                    ("place", "a region or its availability")) if kind in moved]
    return "high", " and ".join(what) + " changed"


APPEARS = "new lines about the model (it may now be offered)"
VANISHES = "the model's lines are gone (it may no longer be offered)"
PLACE_ONLY = "a region or its availability changed"
# A platform starting or stopping a model, or a region change: flagged on the card ("source changed ·
# re-check") and in the run summary, never in the review issue.
QUIET = {APPEARS, VANISHES, PLACE_ONLY}


def classify(before, after, rx):
    """("low" | "high", reason) for one model's lines in one source, before and after."""
    if not before:
        return "high", APPEARS
    if not after:
        return "high", VANISHES
    def layout_record(record):
        if record.startswith("table: {"):
            row = json.loads(record[len("table: "):])
            # Google added a maker possessive to otherwise identical Claude card titles.
            # Keep every tier, rate, context band and regional table assignment intact.
            strip_maker = lambda text: re.sub(r"^Anthropic['’]s (?=Claude\b)", "", text, flags=re.I)
            row["heading"] = strip_maker(row.get("heading", ""))
            row["cells"] = [strip_maker(c) for c in row.get("cells", [])]
            cells = row.get("cells", [])
            while cells and not cells[-1]:
                cells.pop()
            return "table: " + packed(row)
        return record
    # Empty padding at the right edge cannot move a rate into another column.
    # Keep internal blanks and every nonempty context/tier header unchanged.
    before, after = map(lambda rows: set(map(layout_record, rows)), (before, after))
    return compare(sorted(set(before) - set(after)), sorted(set(after) - set(before)), rx)


def video_section(heading):
    # Video generation is a separate product, including unnamed continuation rows.
    return heading.split(" / ")[0].strip(" \u200b").lower() == "video"


def names_a_model(record, rxs):
    if record.startswith(("table: {", "product: {")):
        row = json.loads(record.split(": ", 1)[1])
        # Guardrails text-unit charges are a separate product, not shared model
        # input/output token rates. Scope both old and new records consistently.
        if (video_section(row.get("heading", ""))
                # Alibaba titles its video tables "Video Generation" (older pages: "Video").
                or row.get("heading", "").split(" / ")[0].strip(" \u200b").lower() == "video generation"
                or row.get("heading", "").strip(" \u200b") == "Decision models"
                or row.get("heading", "").strip(" \u200b") == "Google models / Other Google models / Embedding costs"
                or row.get("heading", "") == "Amazon Bedrock pricing / Amazon Bedrock Guardrails"):
            return True
    text = official.norm(record)
    return bool(OTHER_MODEL.search(text)) or any(rx.search(text) for rx in rxs)


def scoped_lines(records, rx, others):
    """A model's lines in a page about it: those naming it, plus those naming no model at all (region rows,
    notes). Lines about other models are not its own."""
    return [r for r in records if (rx and rx.search(official.norm(r))) or not names_a_model(r, others)]


def general_changes(data, config, baseline, current, errors, previous=None):
    """Changed lines in a multi-model document that name no model. Lines about models the dataset does not
    track are ignored; the rest (a residency multiplier, a batch discount, a region list) concern every model
    the document covers, so a changed price, limit, date or region among them is held for review.
    An unreadable source keeps its previous high-risk finding unless its baseline was reviewed since."""
    families = name_families(data["models"])
    rxs = [rx for rx in (model_regex(model, families) for model in data["models"].values()) if rx]
    found = []
    pending = {g["source"]: g for g in (previous or {}).get("pending_general", [])}
    for source in config:
        sid = source["id"]
        snapshot, reviewed = current.get(sid), baseline.get("sources", {}).get(sid)
        if (not reviewed or source.get("auto") or source.get("models") or source.get("facts")
                or source.get("kind") not in DOCUMENT_KINDS):
            continue
        before = set(reviewed.get("records", []))
        # Model-specific wording and proven rates may be accepted in the same source;
        # only a review of its shared lines can resolve this shared-rule finding.
        shared_before = sorted(r for r in before if not names_a_model(r, rxs))
        baseline_digest = hashlib.sha256(packed(shared_before).encode()).hexdigest()
        if not snapshot or sid in errors:
            old = pending.get(sid)
            if old and old.get("risk") == "high" and old.get("baseline_digest") == baseline_digest:
                found.append(dict(old, unchecked=True))
            continue
        after = set(snapshot["records"])
        removed = sorted(r for r in before - after if not names_a_model(r, rxs))
        added = sorted(r for r in after - before if not names_a_model(r, rxs))
        if removed or added:
            risk, reason = compare(removed, added, None)
            risk = "quiet" if risk == "high" and reason == PLACE_ONLY else risk
            found.append(dict(source=sid, url=snapshot["url"], risk=risk, reason=reason, added=added[:12], removed=removed[:12],
                              added_all=added, removed_all=removed, baseline_digest=baseline_digest))
    return found


# ---- Changes the daily check applies itself ----------------------------------------------------------

AUTO_FILE = HERE / "prices-auto.json"
FIELD_WORDS = (("cache_write_12h", r"\b12\s?h(?:our)?\b.*writ|writ.*\b12\s?h(?:our)?\b"),
               ("cache_write_1h", r"\b1\s?h(?:our)?\b.*writ|writ.*\b1\s?h(?:our)?\b"), ("cache_write", r"writ"),
               ("cache_read", r"cache[ds]?\s?(?:hit|read)|cached"), ("out", r"\boutput"), ("in", r"\binput"))
LONG = re.compile(r"long[\s-]context|more than \d+\s?k|over \d+\s?k|>\s?\d+\s?k")
TIER_WORDS = {"standard", "batch", "flex", "priority", "fast", "ultrafast", "global", "regional", "geo", "cris", "region", "us", "eu"}
FIELD_NAMES = {"in": "input", "out": "output", "cache_read": "cache read", "cache_write": "cache write", "cache_write_1h": "1-hour cache write", "cache_write_12h": "12-hour cache write"}
# AWS modality headers and yes/no feature lists mention input/output without naming rates.
# Numeric prices and context limits are still checked before this header-only exclusion.
NON_RATE_COLUMN = re.compile(r"^(?:input|output) modalities$|^(?:yes|no)\b.*\bstructured outputs?\b")


def field_of(text):
    """The rate a column header or row label names ("Cache Hits", "Short context output", "1h Cache Write")."""
    text = text.lower()
    return next((field for field, pattern in FIELD_WORDS if re.search(pattern, text)), None)


def amount(token):
    """A USD amount in a price token; None for a percentage or multiplier."""
    token = token.replace(",", "").strip()
    if "%" in token or re.search(r"[x×]$", token):
        return None
    number = re.search(r"\d+(?:\.\d+)?", token)
    return float(number.group()) if number else None


def offers_of(cell):
    """(path, rates, label words) for every price set in a cell: the listed offer, its shown tiers and their
    long-context rates. Paths are those prices-auto.json uses."""
    out = [("base", cell, (cell.get("tier") or "") + " " + (cell.get("endpoint") or ""))]
    out += [("variant:" + v["label"], v, v["label"] + " " + (v.get("endpoint") or "")) for v in cell.get("variants", [])
            if not v.get("future_only") and not v.get("context_only")]
    out += [(p + "/long_context", o["long_context"], text) for p, o, text in list(out) if isinstance(o.get("long_context"), dict)]
    return out


def row_edits(change, cell, records, parts=None):
    """The rate edits one changed source proves for one offer, or None. Proof: every changed line is a table row
    that reappears with only prices changed, each changed price sits in a column (or beside a row label) that
    names its rate, and exactly one offer in the cell charged the old price there. parts names the rates of a
    cell that lists several ("$1.40 / $0.26 / $4.40" on Fireworks: price_parts in source-config.json)."""
    if cell.get("status") != "priced" or not change["added_all"] or not change["removed_all"]:
        return None
    def row(record):
        if not record.startswith("table: {"):
            return None
        o = json.loads(record[len("table: "):])
        return o.get("heading", ""), o.get("cells", [])
    rows = {"old": [row(r) for r in change["removed_all"]], "new": [row(r) for r in change["added_all"]]}
    if any(r is None for side in rows.values() for r in side):
        return None
    shape = lambda cells: tuple(official.norm(PRICE.sub("#", c)) for c in cells)
    pairs = {}
    for side, found in rows.items():
        for heading, cells in found:
            pairs.setdefault((heading, shape(cells)), {}).setdefault(side, []).append(cells)
    headers = {}
    for record in records:
        r = row(record)
        if r and not any(PRICE.search(c) for c in r[1]) and any(field_of(c) for c in r[1]):
            headers.setdefault((r[0], len(r[1])), set()).add(tuple(r[1]))
    edits = []
    for (heading, _), sides in pairs.items():
        if len(sides.get("old", [])) != 1 or len(sides.get("new", [])) != 1:
            return None
        old, new = sides["old"][0], sides["new"][0]
        found = headers.get((heading, len(old)), set())
        header = next(iter(found)) if len(found) == 1 else None
        label = " ".join(c for c in old if not PRICE.search(c))
        for i, (a, b) in enumerate(zip(old, new)):
            if a == b:
                continue
            ta, tb = PRICE.findall(a), PRICE.findall(b)
            if not ta or len(ta) != len(tb) or (len(ta) > 1 and len(ta) != len(parts or [])):
                return None
            column = header[i] if header else ""
            for j, (sa, sb) in enumerate(zip(ta, tb)):
                va, vb = amount(sa), amount(sb)
                if va is None or vb is None:
                    return None
                if va == vb:
                    continue
                field = parts[j] if len(ta) > 1 else field_of(column) or field_of(label)
                if not field:
                    return None
                long = bool(LONG.search((column + " " + label + " " + heading).lower()))
                hits = [(path, o, text) for path, o, text in offers_of(cell)
                        if path.endswith("/long_context") == long and o.get(field) is not None and abs(o[field] - va) < 1e-9]
                if len(hits) > 1:
                    # The row label, column or table names the tier ("Geo CRIS", "Priority", "Batch pricing").
                    words = set(official.norm(label + " " + column).split()) | (TIER_WORDS & set(official.norm(heading).split()))
                    score = {path: len(words & set(official.norm(text).split())) for path, _, text in hits}
                    best = max(score.values())
                    hits = [h for h in hits if score[h[0]] == best] if best else hits
                if len(hits) != 1 or hits[0][1].get("promotion"):
                    return None
                edits.append(dict(offer=hits[0][0], field=field, old=va, new=vb))
    return edits or None


# Pages of the compared platforms (not the makers' own APIs), searched for new top-50 models.
PLATFORM_SOURCES = ("dbx-", "fireworks-", "aws-", "az-", "azure-", "gcp-", "vertex-", "alibaba-", "ali-")
EFFORT = re.compile(r"\s*\([^)]*\)|[\s_-]+(?:high|xhigh|max|low|medium|minimal|agent)$", re.I)


def name_pattern(name):
    """A pattern for an arena display name on a platform page: "muse-spark-1.3-max" finds "Muse Spark 1.3" and
    "muse-spark-1-3". Effort suffixes are dropped; every other word must appear."""
    base = official.norm(EFFORT.sub("", EFFORT.sub("", name)))
    parts = [re.escape(t) for t in re.split(r"[\s.]+", base) if t]
    return re.compile(r"(?<![a-z0-9])" + r"[\s._-]*".join(parts) + r"(?![a-z0-9]|[._-]?\d)") if parts else None


def unpriced_on_platforms(unpriced, current, skip, today=None):
    """Top-50 models with no reviewed prices whose name appears on a compared platform's page: each probably
    needs adding. skip = names a platform shows but does not sell with general access (not_sold)."""
    today = today or dt.datetime.now(HKT).date()
    excluded = set()
    for entry in skip:
        if isinstance(entry, str):
            excluded.add(official.norm(entry))
        elif isinstance(entry, dict) and isinstance(entry.get("name"), str):
            try:
                through = dt.date.fromisoformat(entry.get("through", ""))
            except (TypeError, ValueError):
                continue  # Invalid deadlines cannot suppress discovery.
            if today <= through:
                excluded.add(official.norm(entry["name"]))
    found = []
    for model in unpriced:
        rx = name_pattern(model["name"])
        if not rx or official.norm(model["name"]) in excluded:
            continue
        where = sorted(sid for sid, snap in current.items() if sid.startswith(PLATFORM_SOURCES)
                       and any(rx.search(official.norm(r)) for r in snap["records"]))
        if where:
            found.append(dict(model, sources=where))
    return found


def ranking_discovery(path, today):
    if path is None:
        return [], {}
    try:
        status = json.loads(path.read_text())
        if not isinstance(status, dict) or status.get("schema") != 1:
            raise ValueError("Invalid Arena discovery report.")
        models = status.get("models", [])
        if not isinstance(models, list) or any(not isinstance(m, dict) or not isinstance(m.get("name"), str)
                                              or type(m.get("rank")) is not int for m in models):
            raise ValueError("Invalid Arena candidate list.")
        if status.get("checked_at") != today.isoformat() or status.get("last_successful_read") != today.isoformat():
            status.setdefault("error", "Arena ranking was not successfully read today; last read: " + str(status.get("last_successful_read")))
        return models, {k: v for k, v in status.items() if k != "models"}
    except (OSError, ValueError) as error:
        return [], dict(error="Arena discovery report unavailable: " + str(error), last_successful_read=None)


def proven_edits(data, changes, current, dbx, sources):
    """Every edit the live sources prove: Databricks rates from its DBU tables, and table rows where only a
    price moved. A source with a conflicting rate keeps its entire change for review."""
    out = [dict(model=key, platform="databricks", source="dbx-prices", **e) for key, edits in dbx.items() for e in edits]
    endpoints = {r.split(": ", 1)[1] for r in (current.get("dbx-models") or {}).get("records", []) if r.startswith("endpoint: ")}
    for e in out:
        if e["offer"] == "new":
            slug = "databricks-" + re.sub(r"[^a-z0-9]+", "-", data["models"][e["model"]]["name"].lower()).strip("-")
            if slug in endpoints:
                e["model_id"] = slug
    for c in changes:
        if c["risk"] != "high" or "model checkpoint/version" in c.get("reason", "") or c["platform"] == "databricks" or c["source"] not in current:
            continue
        parts = next((s.get("price_parts") for s in sources if s["id"] == c["source"]), None)
        edits = row_edits(c, data["models"][c["model"]]["platforms"][c["platform"]], current[c["source"]]["records"], parts)
        if edits:
            out += [dict(model=c["model"], platform=c["platform"], source=c["source"], url=c["url"], **e) for e in edits]
    target = {}
    for e in out:
        target.setdefault((e["model"], e["platform"], e["offer"], e["field"]), set()).add(e["new"])
    blocked = {(e["model"], e["platform"], e["source"]) for e in out
               if len(target[(e["model"], e["platform"], e["offer"], e["field"])]) != 1}
    return [e for e in out if (e["model"], e["platform"], e["source"]) not in blocked]


def usd(value):
    return f"${value:.2f}" if round(value, 2) == value else f"${value:g}"


def describe(edit, data):
    model = data["models"].get(edit["model"], {}).get("name", edit["model"])
    if edit["offer"] == "new":
        return f"{model} · {edit['platform']}: now priced from its DBU table at {usd(edit['rates']['in'])} / {usd(edit['rates']['out'])}"
    tier = "" if edit["offer"] == "base" else " (" + edit["offer"].replace("variant:", "").replace("/long_context", ", long context") + ")"
    return f"{model} · {edit['platform']}{tier}: {FIELD_NAMES[edit['field']]} {usd(edit['old'])} → {usd(edit['new'])}"


def apply_edits(edits, today):
    """Adds proven edits to prices-auto.json and rebuilds; a model whose edits break the build's checks
    (a Claude cache-hit share, a +10% regional tier, the validator) keeps its old rates for review.
    Returns the edits that were kept."""
    if not edits:
        return []
    original = AUTO_FILE.read_text()
    def attempt(chosen):
        doc = json.loads(original)
        doc["changes"] = doc.get("changes", []) + [dict(date=today.isoformat(), **e) for e in chosen]
        AUTO_FILE.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
        valid = all(subprocess.run([sys.executable, str(HERE / script)], capture_output=True, text=True).returncode == 0
                    for script in ("build-data.py", "validate-data.py"))
        if not valid:
            return False
        rebuilt = json.loads((HERE.parent / "v2-data.json").read_text())
        return applied_rates_match(rebuilt, chosen)
    if attempt(edits):
        return edits
    kept = []
    groups = {}
    for e in edits:
        groups.setdefault((e["model"], e["platform"]), []).append(e)
    for group in groups.values():
        if attempt(kept + group):
            kept += group
    if not attempt(kept):
        AUTO_FILE.write_text(original)
        subprocess.run([sys.executable, str(HERE / "build-data.py")], capture_output=True, text=True, check=True)
        return []
    return kept


def applied_rates_match(data, edits):
    """A successful build is insufficient: every proposed edit must reach its target rate."""
    for e in edits:
        cell = data.get("models", {}).get(e["model"], {}).get("platforms", {}).get(e["platform"], {})
        if e["offer"] == "new":
            if cell.get("status") != "priced" or any(cell.get(f) != v for f, v in e["rates"].items()):
                return False
            if e.get("priority") and not any(all(v.get(f) == rate for f, rate in e["priority"].items())
                                             for v in cell.get("variants", []) if v.get("service_tier") == "priority"):
                return False
        else:
            _, rates = build_data.find_offer(cell, e["offer"])
            if rates is None or rates.get(e["field"]) != e["new"]:
                return False
    return True


def accept_low_risk(baseline, current, changes, errors, alerts, general=()):
    """The reviewed baseline after accepting today's low-risk changes. Every line in a high-risk change (about a
    model, or naming none) stays as reviewed; a source without a reviewed baseline waits for --record-baseline."""
    out = dict(baseline, sources=dict(baseline.get("sources", {})))
    held = {}
    for c in [*changes, *general]:
        if c["risk"] in ("high", "quiet"):
            added, removed = held.setdefault(c["source"], (set(), set()))
            added |= set(c["added_all"])
            removed |= set(c["removed_all"])
    for sid, snapshot in current.items():
        if sid in errors or sid not in out["sources"]:
            continue
        added, removed = held.get(sid, (set(), set()))
        if not added and not removed:
            out["sources"][sid] = snapshot
            continue
        kept = sorted((set(snapshot["records"]) - added) | removed)
        out["sources"][sid] = dict(snapshot, records=kept, digest=hashlib.sha256(packed(kept).encode()).hexdigest())
    # Retirements and promotions switch on their dates by themselves; record them as seen. A tier verified only
    # through a date stays due until someone re-checks its rates and records the baseline.
    out["acknowledged_lifecycle"] = sorted(set(baseline.get("acknowledged_lifecycle", [])) |
                                           {alert_key(a) for a in alerts if abs(a["days"]) <= DUE_WINDOW and not needs_action(a)})
    return out


def cell_checks(data, config, baseline, current, errors, fact_issues, previous, today, general=(), gone=(), applied=None, auto_regions=(), feed_issues=None):
    """Per model and platform: verified today, or the sources whose lines about it changed. general =
    general_changes(); gone = Databricks endpoints missing from its region tables; applied = changes whose new
    rates the check applied itself, {(model, platform, source): reason}; auto_regions = (model, source) pairs whose
    regions update-endpoints.py rebuilds from that source."""
    day = today.isoformat()
    applied = applied or {}
    held = {g["source"] for g in general if g["risk"] == "high"}
    wording = {g["source"] for g in general if g["risk"] == "low"}
    families = name_families(data["models"])
    rxs = {key: model_regex(model, families) for key, model in data["models"].items()}
    feed_issues = feed_issues or {}
    aws_feeds = [s["id"] for s in config if s.get("kind") == "aws"]
    meta_index = {}
    for source in config:
        for meta in source.get("meta", []):
            meta_index.setdefault(meta, []).append(source["id"])
    by_id = {source["id"]: source for source in config}
    old = (previous or {}).get("cells", {})
    cells, changes = {}, []
    for key, model in data["models"].items():
        rx = rxs[key]
        others = [r for k, r in rxs.items() if k != key and r]
        for pl, cell in model["platforms"].items():
            # A source scoped to some models (a model card, say) checks only those models. Databricks offers
            # always depend on its DBU tables, so a price published for a pending offer is noticed.
            deps = [sid for sid in cell_sources(cell, meta_index) if key in by_id[sid].get("models", [key])]
            if pl == "databricks":
                deps = sorted(set(deps) | {s["id"] for s in config if s.get("facts") == "dbx-prices"})
            if pl == "bedrock" and cell.get("status") == "priced" and rx:
                # A model card can stay unchanged while AWS reprices the model in its price feed.
                deps = sorted(set(deps) | {sid for sid in aws_feeds
                                           if relevant((baseline.get("sources", {}).get(sid) or {}).get("records", []), rx)
                                           or relevant((current.get(sid) or {}).get("records", []), rx)})
            if not deps:
                continue
            offered = cell.get("status") in ("priced", "dedicated") or cell.get("available")
            ref = key + "|" + pl
            changed, quiet, unchecked, accepted = [], [], [], []
            for sid in deps:
                if sid in errors or sid not in current:
                    unchecked.append(sid)
                    continue
                if by_id[sid].get("auto"):
                    continue  # regenerated from the source by update-endpoints.py
                before = (baseline.get("sources", {}).get(sid) or {}).get("records")
                if before is None:
                    unchecked.append(sid)
                    continue
                after = current[sid]["records"]
                if sid in held:
                    unchecked.append(sid)  # a line naming no model changed a price, date or region
                if by_id[sid].get("models"):
                    rb, ra = scoped_lines(before, rx, others), scoped_lines(after, rx, others)
                else:
                    rb, ra = relevant(before, rx), relevant(after, rx)
                if not rb and not ra:
                    # No line names the model: still not offered, or (for an offered model) only a
                    # whole-source match or a low-risk shared diff can confirm nothing changed.
                    if offered and set(before) != set(after) and sid not in wording:
                        unchecked.append(sid)
                    continue
                observed_versions = {token for record in ra for token in risk_tokens(record, rx) if token.startswith("version:")}
                reviewed_versions = {token for token in risk_tokens("text: " + cell.get("snapshot", ""), rx) if token.startswith("version:")}
                # Check against the actual published snapshot too. A mixed or already accepted
                # source baseline must not hide a checkpoint that the dataset has not reviewed.
                snapshot_changed = bool(cell.get("snapshot") and observed_versions and observed_versions != reviewed_versions)
                if set(rb) != set(ra) or snapshot_changed:
                    risk, reason = ("high", "a model checkpoint/version changed from the reviewed dataset snapshot") if snapshot_changed else classify(rb, ra, rx)
                    proof = (key, pl, "dbx-prices" if by_id[sid].get("facts") == "dbx-prices" else sid)
                    version_change = "model checkpoint/version" in reason
                    if risk == "high" and proof in applied and not version_change:
                        risk, reason = "applied", applied[proof]
                    if risk == "high" and not version_change and pl == "databricks" and by_id[sid].get("facts") == "dbx-prices" and key not in fact_issues:
                        risk, reason = "low", "every rate still matches the DBU table"
                    if risk == "high" and reason == PLACE_ONLY and (key, sid) in auto_regions:
                        risk, reason = "applied", "regions updated from the model card"
                    risk = "quiet" if risk == "high" and reason in QUIET else risk
                    (changed if risk == "high" else quiet if risk == "quiet" else accepted).append(sid)
                    added, removed = sorted(set(ra) - set(rb)), sorted(set(rb) - set(ra))
                    added_all, removed_all = added, removed
                    if snapshot_changed and not added:
                        added = [record for record in ra if any(t.startswith("version:") for t in risk_tokens(record, rx))]
                    if snapshot_changed and not removed:
                        removed = ["dataset snapshot: " + cell["snapshot"]]
                    changes.append(dict(model=key, name=model.get("name", key), platform=pl, source=sid, url=current[sid]["url"],
                                        risk=risk, reason=reason, added=added[:12], removed=removed[:12], added_all=added_all, removed_all=removed_all))
            if pl == "databricks" and key in fact_issues:
                (quiet if all(dbx_availability(t) for t in fact_issues[key]) else changed).append("dbx-prices")
            if pl == "databricks" and key in gone:
                quiet.append("dbx-regions")
            if ref in feed_issues:
                changed.append("price-feed")
            last = old.get(ref, {})
            # A failed read cannot resolve an earlier finding. Logical Databricks sources
            # cover several physical pages, so retain those flags when any such page fails.
            pending = [sid for sid in last.get("sources", []) if sid in unchecked or
                       (sid == "dbx-prices" and any(by_id[s].get("facts") == "dbx-prices" for s in unchecked)) or
                       (sid == "dbx-regions" and any(by_id[s].get("auto") for s in unchecked))]
            if last.get("changed_at"):
                (quiet if last.get("quiet") else changed).extend(pending)
            verified = max(filter(None, [last.get("verified"), cell.get("pricing_checked_at")]), default=None)
            if changed:
                cells[ref] = dict(verified=verified, changed_at=last.get("changed_at") or day, sources=sorted(set(changed)))
            elif quiet:
                cells[ref] = dict(verified=verified, changed_at=last.get("changed_at") or day, sources=sorted(set(quiet)), quiet=True)
            elif unchecked:
                cells[ref] = dict(verified=verified, unchecked=unchecked)
            else:
                cells[ref] = dict(verified=day, accepted=accepted) if accepted else dict(verified=day)
            if unchecked:
                cells[ref]["unchecked"] = sorted(set(unchecked))
    return cells, changes


def issue_markdown(report, cells, changes, fact_issues, data, listed, failing=None, general=(), unrecorded=(), gone=None, last_read=None, new_models=(),
                   feed_issues=None, launches=()):
    """The rolling GitHub issue: only what a person needs to act on. failing = sources not read for STALE_DAYS
    days or more (a single failed read is usually temporary)."""
    failing = report["sources_failed"] if failing is None else failing
    gone, last_read = gone or {}, last_read or {}
    name = lambda key: data["models"].get(key, {}).get("name", key)
    review = sorted({ref for ref, c in cells.items() if c.get("changed_at") and not c.get("quiet") and ref.split("|")[0] in listed})
    verified = sum(1 for ref, c in cells.items() if c.get("verified") == report["checked_at"] and ref.split("|")[0] in listed)
    low = sum(1 for c in changes if c.get("risk") == "low" and c["model"] in listed) + sum(1 for g in general if g["risk"] == "low")
    done = sum(1 for c in changes if c.get("risk") == "applied" and c["model"] in listed)
    lines = [f"Daily check {report['checked_at']}: {verified} listed offers verified today; {len(review)} need review; "
             f"{done} price changes applied and {low} low-risk changes accepted automatically; {len(report['sources_failed'])} sources could not be read; "
             f"{len(report.get('databricks_coverage', []))} Databricks catalog/pricing gaps.", ""]
    lines += coverage_markdown(report.get("databricks_coverage", []))
    if report.get("ranking_error"):
        lines += ["## Arena ranking could not be checked", "",
                  "The published order is unchanged. Platform sources are still checked against the last observed top 50; newer Arena entries cannot be detected until access is restored.", "",
                  "Last successful Arena read: " + str(report.get("ranking", {}).get("last_successful_read") or "unknown"), "",
                  report["ranking_error"], ""]
    if new_models:
        lines += ["## New top-50 models a platform seems to sell", "",
                  "Each has no prices on the page yet. Ask Claude to add it; if no platform sells it with general access, add its name to "
                  "`not_sold` in `ranking-config.json`. The item clears once the model is added.", ""]
        lines += [f"- **#{m['rank']} {m['name']}** ({m['maker']}): named on " + ", ".join(m["sources"]) for m in new_models] + [""]
    if launches:
        lines += ["## New models on Databricks or Bedrock that the page does not track", "",
                  "Arena has not ranked them, so they are not on the page. Add verified prices to `catalog.json` and a pattern to "
                  "`ranking-config.json` so a model appears the day Arena ranks it; record the reviewed baseline to dismiss one the page does not need.", ""]
        lines += [f"- **{c['name']}** · [{c['source']}]({c['url']}) · `{c['record']}`" for c in launches] + [""]
    feed_issues = {ref: v for ref, v in (feed_issues or {}).items() if ref.split("|")[0] in listed}
    if feed_issues:
        lines += ["## Bedrock and Azure prices that differ from their price feeds", "",
                  "The platform's own price feed lists a different base rate. Update `catalog.json` after checking the feed and the model card.", ""]
        lines += [f"- **{name(ref.split('|')[0])}** · {ref.split('|')[1]}: " + "; ".join(v) for ref, v in sorted(feed_issues.items())] + [""]
    fact_issues = {k: [t for t in v if not dbx_availability(t)] for k, v in fact_issues.items() if k in listed}
    fact_issues = {k: v for k, v in fact_issues.items() if v}
    if fact_issues:
        lines += ["## Databricks prices that differ from its DBU tables", ""]
        lines += [f"- **{name(k)}**: " + "; ".join(v) for k, v in sorted(fact_issues.items())]
        lines.append("")
    shown = [c for c in changes if c["model"] in listed and c.get("risk", "high") == "high"]
    if shown:
        lines += ["## Official sources whose lines about a model changed", ""]
        for c in shown[:60]:
            lines.append(f"- **{c['name']}** · {c['platform']} · [{c['source']}]({c['url']}) · {c.get('reason', '')}")
            lines += [f"  - `+ {r[:220]}`" for r in c["added"][:4]] + [f"  - `- {r[:220]}`" for r in c["removed"][:4]]
        if len(shown) > 60:
            lines.append(f"- … and {len(shown) - 60} more (see the run's JSON artifact)")
        lines.append("")
    # A fresh diff was successfully read. Report only earlier findings without a current
    # diff here, rather than calling them unreadable because another dependency is pending.
    pending = {ref: sorted(set(cells[ref]["sources"]) -
                          {c["source"] for c in shown if ref == c["model"] + "|" + c["platform"]})
               for ref in review if cells[ref].get("unchecked")}
    pending = {ref: sources for ref, sources in pending.items() if sources}
    if pending:
        lines += ["## Unresolved changes that could not be rechecked", "",
                  "The earlier source-change findings remain open until their sources can be read and the changes resolved.", ""]
        lines += [f"- **{name(ref.split('|')[0])}** · {ref.split('|')[1]}: " + ", ".join(sources) for ref, sources in pending.items()]
        lines.append("")
    held = [g for g in general if g["risk"] == "high"]
    if held:
        lines += ["## Lines that name no model but changed a price, date or region", "",
                  "They can apply to every model the source covers (a residency multiplier, a batch discount, a region list). "
                  "Until they are reviewed, those offers keep their last verified date.", ""]
        for g in held:
            lines.append(f"- [{g['source']}]({g['url']}) · {g['reason']}")
            lines += [f"  - `+ {r[:220]}`" for r in g["added"][:4]] + [f"  - `- {r[:220]}`" for r in g["removed"][:4]]
        lines.append("")
    if unrecorded:
        lines += ["## Sources without a reviewed baseline", "", "Check each source, then record the reviewed baseline. Until then its offers keep their last verified date.", ""]
        lines += [f"- {sid}" for sid in unrecorded] + [""]
    if failing:
        lines += [f"## Sources not read for {STALE_DAYS} days or more", ""]
        lines += [f"- {sid} (last read {last_read.get(sid) or 'unknown'}): {report['sources_failed'][sid]}" for sid in sorted(failing)] + [""]
    due = report.get("lifecycle_due") or []
    action = [a for a in due if needs_action(a)]
    if action:
        lines += [f"## Tier rates expiring within {DUE_WINDOW} days or overdue", "",
                  "After that date the tier shows \"not verified\". Re-check its rates and update `catalog.json`, then record the reviewed baseline. Overdue findings stay open until resolved.", ""]
        lines += [f"- {a['model']} · {a['platform']} · {a['event']} {a['date']} ({a['state']})" for a in action] + [""]
    scheduled = [a for a in due if not needs_action(a)]
    if scheduled:
        lines += [f"## Dates within {DUE_WINDOW} days (the page switches on its own)", ""]
        lines += [f"- {a['model']} · {a['platform']} · {a['event']} {a['date']} ({a['state']})" for a in scheduled] + [""]
    lines += ["## How to resolve", "",
              "1. Open each source, confirm the change, and update `llm-pricing/v2-maintenance/catalog.json`.",
              "2. Run `python v2-maintenance/build-data.py` and the tests, then push to `main` with `(issue #<number>)` in the commit message.",
              "3. Pushing to `main` with the open review issue number automatically runs the refresh, records the reviewed baseline and closes this issue when nothing is left (or manually: Actions → *LLM pricing v2 daily refresh* → Run workflow, tick **Record the reviewed baseline**).",
              "",
              "Price changes the check can prove from the official source (Databricks' DBU tables, or a table row where only the price moved) are applied automatically; changes that leave every price, rate, limit, date and region untouched, and lines about models the page does not track, are accepted (a new model from a tracked family on Databricks or Bedrock stays listed above until reviewed). Both are listed in the run summary.", ""]
    return "\n".join(lines), review


def markdown_report(report):
    lines = ["# LLM pricing v2 source review", "", report["checked_at"], "",
             f"{report['sources_checked']} official sources checked; {len(report['changes'])} changed; {len(report['sources_failed'])} failed.",
             "", "This report flags source changes for human review. It does not publish prices or infer new model rates.", ""]
    lines += coverage_markdown(report.get("databricks_coverage", []))
    if report["sources_failed"]:
        lines.extend(["## Sources requiring attention", ""])
        for sid, error in report["sources_failed"].items():
            lines.append(f"- {sid}: {error}")
        lines.append("")
    if report.get("lifecycle_due"):
        lines.extend([f"## Dates within {DUE_WINDOW} days and overdue tier rates", "",
                      "Retirements and promotions switch on their dates by themselves and are acknowledged automatically. A tier verified "
                      "only through a date needs its rates re-checked; it stays listed until a reviewed baseline is recorded.", ""])
        for alert in report["lifecycle_due"]:
            lines.append(f"- {alert['model']} · {alert['platform']} · {alert['event']} {alert['date']} ({alert['state']})" + (" · re-check needed" if needs_action(alert) else ""))
        lines.append("")
    if report["lifecycle_alerts"]:
        lines.extend([f"## Events within {ALERT_WINDOW} days and overdue tier rates", "", "| Model | Platform | Event | Date | State |", "|---|---|---|---|---|"])
        for alert in report["lifecycle_alerts"]:
            lines.append("| " + " | ".join(str(alert[k]) for k in ("model", "platform", "event", "date", "state")) + " |")
        lines.append("")
    for change in report["changes"]:
        lines.extend(["## " + change["source"], "", change["url"], "", f"{len(change['added'])} added records; {len(change['removed'])} removed records.", "", "```diff"])
        diff = change["diff"].splitlines()
        lines.extend(line.replace("```", "'''" ) for line in diff[:150])
        if len(diff) > 150:
            lines.append("... Full diff is included in the JSON artifact.")
        lines.extend(["```", ""])
    if not report["changes"] and not report["sources_failed"] and not report.get("lifecycle_due"):
        lines.extend(["No pricing, model-catalog or lifecycle source-record changes against the reviewed baseline.", ""])
    return "\n".join(lines)


def sources_read(previous, sources, current, today):
    """The last day each source was read, carried from run to run in v2-checks.json."""
    if previous and "sources_read" in previous:
        read = dict(previous["sources_read"])
    elif previous:
        read = {s["id"]: previous["checked_at"] for s in sources if s["id"] not in previous.get("sources_failed", [])}
    else:
        read = {}
    read.update({sid: today.isoformat() for sid in current})
    return {s["id"]: read[s["id"]] for s in sources if s["id"] in read}


def stale(errors, last_read, today):
    """Failed sources not read for STALE_DAYS days or more: one failed read, same-day re-runs and a source that
    fails every other day are not listed."""
    return sorted(sid for sid in errors if not last_read.get(sid) or (today - dt.date.fromisoformat(last_read[sid])).days >= STALE_DAYS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, help="Use previously downloaded official source files (offline).")
    parser.add_argument("--report-dir", type=Path, required=True)
    parser.add_argument("--record-baseline", action="store_true", help="Explicitly record a reviewed baseline. Never used by scheduled runs.")
    parser.add_argument("--checks", type=Path, help="Write per-offer verification dates (the page's v2-checks.json).")
    parser.add_argument("--issue", type=Path, help="Write the review-issue Markdown here (empty file when nothing needs review).")
    parser.add_argument("--fail-on-change", action="store_true", help="Exit 2 when anything needs review (the issue is written).")
    parser.add_argument("--accept-low-risk", action="store_true", help="Record low-risk changes (no price, rate or date moved) in the reviewed baseline.")
    parser.add_argument("--apply-proven", action="store_true", help="Apply price changes the official sources prove (prices-auto.json), rebuild and validate.")
    parser.add_argument("--unpriced", type=Path, help="update-ranking.py --unpriced output: top-N models with no reviewed prices.")
    parser.add_argument("--applied", type=Path, help="Write one line per price change applied automatically (for the commit message).")
    parser.add_argument("--as-of", default=dt.datetime.now(HKT).date().isoformat(), help="Run date (default: today in Hong Kong).")
    args = parser.parse_args()
    today = dt.date.fromisoformat(args.as_of)
    sources = json.loads((HERE / "source-config.json").read_text())
    current, errors = {}, {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(collect_one, source, args.cache_dir): source for source in sources}
        for future in concurrent.futures.as_completed(futures):
            sid = futures[future]["id"]
            try:
                current[sid] = future.result()
                print(sid + ": " + str(len(current[sid]["records"])) + " records", flush=True)
            except Exception as error:
                errors[sid] = clean(str(error))[:500]
                print(sid + ": source failed — " + errors[sid], flush=True)
    current = dict(sorted(current.items()))
    baseline_file = HERE / "source-baseline.json"
    data = json.loads((HERE.parent / "v2-data.json").read_text())
    if args.record_baseline:
        if errors:
            raise SystemExit("Baseline was not written because one or more sources failed.")
        previous = json.loads(baseline_file.read_text()) if baseline_file.exists() else {}
        # Recording the baseline also acknowledges the lifecycle events reviewed with it.
        alerts = time_alerts(data, today)
        acknowledged = sorted(set(previous.get("acknowledged_lifecycle", [])) | {alert_key(a) for a in due_alerts(alerts, [])})
        recorded = {sid: {k: v for k, v in snapshot.items() if k != "facts"} for sid, snapshot in current.items()}
        baseline_file.write_text(json.dumps(dict(schema=1, checked_at=today.isoformat(), acknowledged_lifecycle=acknowledged, sources=recorded), ensure_ascii=False, indent=1) + "\n")
        print("Reviewed source baseline recorded; pricing data unchanged.")
        return
    if not baseline_file.exists():
        raise SystemExit("No reviewed baseline; collect and review one with --record-baseline first.")
    baseline = json.loads(baseline_file.read_text())
    report = make_report(baseline, current, errors, data, today)
    facts = {}
    for snapshot in current.values():
        facts.update(snapshot.pop("facts", None) or {})
    complete = not any(s.get("facts") == "dbx-prices" and s["id"] in errors for s in sources)
    fact_issues = dbx_fact_issues(data, facts, today, complete) if facts else {}
    previous = json.loads(args.checks.read_text()) if args.checks and args.checks.exists() else None
    ranking_file = HERE.parent / "v2-ranking.json"
    listed = set(json.loads(ranking_file.read_text())["models"]) if ranking_file.exists() else set(data["models"])
    auto_file = HERE / "endpoints-auto.json"
    auto = json.loads(auto_file.read_text()) if auto_file.exists() else {}
    gone = {k: e["missing_since"] for k, e in auto.get("databricks", {}).items() if e.get("missing_since") and k in listed}
    auto_regions = {(s["models"][0], s["id"]) for s in sources
                    if s["id"].startswith("aws-card-") and len(s.get("models", [])) == 1
                    and auto.get("bedrock", {}).get(s["models"][0], {}).get("read_at") == today.isoformat()}  # read today, so its regions are current
    general = general_changes(data, sources, baseline, current, errors, previous)
    feed_issues = feed_check(data, current, today)
    launches = launch_candidates(data, sources, baseline, current)
    cells, changes = cell_checks(data, sources, baseline, current, errors, fact_issues, previous, today, general, gone, None, auto_regions, feed_issues)
    applied = []
    if args.apply_proven:
        applied = apply_edits(proven_edits(data, changes, current, dbx_edits(data, facts, today, complete) if facts else {}, sources), today)
        if applied:
            # Check again against the rebuilt data: the applied rates now match their sources.
            data = json.loads((HERE.parent / "v2-data.json").read_text())
            fact_issues = dbx_fact_issues(data, facts, today, complete) if facts else {}
            feed_issues = feed_check(data, current, today)
            done = {}
            for e in applied:
                done.setdefault((e["model"], e["platform"], e["source"]), []).append(describe(e, data))
            done = {k: "applied automatically: " + "; ".join(v) for k, v in done.items()}
            cells, changes = cell_checks(data, sources, baseline, current, errors, fact_issues, previous, today, general, gone, done, auto_regions, feed_issues)
    report["databricks_coverage"] = dbx_coverage(data, current, facts, complete, previous)
    unpriced, ranking_status = ranking_discovery(args.unpriced, today)
    report["ranking"] = ranking_status
    if ranking_status.get("error"):
        report["ranking_error"] = ranking_status["error"]
    new_models = unpriced_on_platforms(unpriced, current, json.loads((HERE / "ranking-config.json").read_text()).get("not_sold", []), today)
    last_read = sources_read(previous, sources, current, today)
    failing = stale(errors, last_read, today)
    unrecorded = sorted(sid for sid in current if sid not in baseline.get("sources", {}))
    issue, review = issue_markdown(report, cells, changes, fact_issues, data, listed, failing, general, unrecorded, gone, last_read, new_models,
                                   feed_issues, launches)
    listed_feeds = {ref: v for ref, v in feed_issues.items() if ref.split("|")[0] in listed}
    listed_facts = {k: v for k, v in fact_issues.items() if k in listed and not all(dbx_availability(t) for t in v)}
    held = [g for g in general if g["risk"] == "high"]
    action = [a for a in report["lifecycle_due"] if needs_action(a)]
    needs_review = bool(review or listed_facts or listed_feeds or launches or failing or held or unrecorded or action or new_models
                        or report.get("ranking_error") or report["databricks_coverage"])
    pending_general = [dict(g) for g in held]
    quiet = [c for c in changes if c["risk"] == "quiet"] + [g for g in general if g["risk"] == "quiet"]
    accepted = [c for c in changes if c["risk"] == "low"] + [g for g in general if g["risk"] == "low"]
    if args.accept_low_risk:
        # A launch stays in the issue until reviewed: keep its new catalog / index line out of the baseline.
        updated = accept_low_risk(baseline, current, changes, errors, report["lifecycle_alerts"], [*general, *launches])
        # The baseline is 3.6 MB: rewrite it only when something in it changed.
        if updated["sources"] != baseline.get("sources") or updated["acknowledged_lifecycle"] != baseline.get("acknowledged_lifecycle", []):
            updated["checked_at"] = today.isoformat()
            baseline_file.write_text(json.dumps(updated, ensure_ascii=False, indent=1) + "\n")
    for c in [*changes, *general, *launches]:
        c.pop("added_all", None)
        c.pop("removed_all", None)
    report.update(dbx_price_issues=fact_issues, feed_price_issues=feed_issues, launches=launches, model_changes=changes, unattributed_changes=general)
    args.report_dir.mkdir(parents=True, exist_ok=True)
    stem = "source-review-" + today.isoformat()
    (args.report_dir / (stem + ".json")).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    summary = markdown_report(report)
    if accepted:
        summary += "\n## Accepted automatically (low risk)\n\n" + "\n".join(
            f"- {c['name']} · {c['platform']} · {c['source']}: {c['reason']}" if "model" in c else f"- {c['source']} · lines naming no model: {c['reason']}"
            for c in accepted) + "\n"
    if quiet:
        summary += "\n## Flagged on the card, no issue (a platform starting or stopping a model, or a region change)\n\n" + "\n".join(
            f"- {c['name']} · {c['platform']} · {c['source']}: {c['reason']}" if "model" in c else f"- {c['source']} · lines naming no model: {c['reason']}"
            for c in quiet) + "\n"
    if applied:
        summary += "\n## Applied automatically (proven by the official source)\n\n" + "\n".join(f"- {describe(e, data)} ({e['source']})" for e in applied) + "\n"
    (args.report_dir / (stem + ".md")).write_text(summary)
    if args.applied:
        args.applied.write_text("".join(describe(e, data) + "\n" for e in applied))
    if args.checks:
        repo = os.environ.get("GITHUB_REPOSITORY")
        names = lambda ref: data["models"][ref.split("|")[0]].get("name", ref) + " · " + ref.split("|")[1]
        checks = dict(schema=1, checked_at=today.isoformat(), sources_checked=len(current), sources_failed=sorted(errors), sources_read=last_read,
                      pending_general=pending_general, ranking=ranking_status, databricks_coverage=report["databricks_coverage"],
                      launches=[dict(name=c["name"], source=c["source"]) for c in launches],
                      review=[names(ref) for ref in review],
                      issue_url=f"https://github.com/{repo}/issues?q=is%3Aopen+label%3Allm-pricing-review" if repo else None,
                      cells=dict(sorted(cells.items())))
        if previous and previous.get("issue_url") and not repo:
            checks["issue_url"] = previous["issue_url"]
        args.checks.write_text(json.dumps(checks, ensure_ascii=False, indent=1) + "\n")
    if args.issue:
        args.issue.write_text(issue if needs_review else "")
    verified = sum(1 for c in cells.values() if c.get("verified") == today.isoformat())
    print(f"Review report: {verified} offers verified today; {len(review)} listed offers need review; {len(applied)} price changes applied; {len(held)} sources with changed lines naming no model; "
          f"{len(accepted)} low-risk changes accepted; {len(report['changes'])} changed sources; {len(errors)} failed sources ({len(failing)} for {STALE_DAYS}+ days); "
          f"{len(action)} tier dates to re-check.")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        # Upcoming dates show as run annotations even while they are not yet due.
        for alert in report["lifecycle_alerts"]:
            print(f"::warning title=Lifecycle {alert['date']}::{alert['model']} · {alert['platform']} · {alert['event']} ({alert['days']} days)")
    if len(errors) * 2 > len(sources):
        sys.exit(1)
    if args.fail_on_change and needs_review:
        sys.exit(2)


if __name__ == "__main__":
    main()
