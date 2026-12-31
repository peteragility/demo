#!/usr/bin/env python3
"""Order the v2 page by the arena.ai ranking named in ranking-config.json; publishes order only, never prices.

The page shows the reviewed models in arena's top 50 that a compared platform hosts, in rank
order. A model leaves the page when it drops out of the top 50 and returns when it is back.
Writes ../v2-ranking.json only when the listed models or their ranks change.
Exit 0 = ranking current (written or unchanged), 1 = source or parser failure (file untouched).
"""
import argparse
import datetime as dt
import io
import json
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
TARGET = HERE.parent / "v2-ranking.json"
OBSERVED = HERE / "ranking-observed.json"
CHUNK = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', re.S)


def normalize(name):
    return re.sub(r"\s+", " ", re.sub(r"[-_]", " ", name.lower())).strip()


def board_entries(html, board_id):
    """The leaderboard entries embedded in the page's Next.js flight data."""
    payload = "".join(json.loads('"' + chunk + '"') for chunk in CHUNK.findall(html))
    start = payload.find('{"pills":')
    if start < 0:
        raise ValueError("Leaderboard pills not found; the page format may have changed.")
    pills, _ = json.JSONDecoder().raw_decode(payload[start:])
    board = next((p for p in pills.get("pills", []) if p.get("id") == board_id), None)
    if not board:
        raise ValueError("Leaderboard " + board_id + " not found on the page.")
    entries = board.get("entries") or []
    for e in entries:
        if not isinstance(e.get("rank"), int) or not isinstance(e.get("modelDisplayName"), str):
            raise ValueError("Unexpected leaderboard entry shape.")
    return entries


def rank_models(entries, patterns):
    """Best arena rank per priced model; an entry may match one model only."""
    compiled = {key: re.compile(p) for key, p in patterns.items()}
    models, unmatched = {}, []
    for e in sorted(entries, key=lambda x: x["rank"]):
        name = normalize(e["modelDisplayName"])
        hits = [key for key, rx in compiled.items() if rx.search(name)]
        if len(hits) > 1:
            raise ValueError(f"{e['modelDisplayName']!r} matches several models: {hits}")
        if not hits:
            unmatched.append(e)
        elif hits[0] not in models:
            models[hits[0]] = {"rank": e["rank"], "arena": e["modelDisplayName"]}
    return models, unmatched


def build_entries(config, entries, today, previous=None):
    if len(entries) < config.get("minimum_entries", 1):
        raise ValueError(f"Only {len(entries)} leaderboard entries; refusing to reorder the page.")
    entries = [e for e in entries if e["rank"] <= config.get("top", len(entries))]
    top = config.get("top")
    if top and (len(entries) != top or {e["rank"] for e in entries} != set(range(1, top + 1))):
        raise ValueError("Incomplete or duplicate top-50 ranks; refusing to reorder the page.")
    models, unmatched = rank_models(entries, config["models"])
    if not models:
        raise ValueError("No priced model is ranked; refusing to empty the page.")
    # The day each model joined the list (the page tags it New for two weeks). Kept while it stays listed;
    # a model that drops out and returns joins again.
    old = (previous or {}).get("models", {})
    for key, m in models.items():
        m["since"] = old.get(key, {}).get("since") or today
    ranking = dict(schema=1, source=config["source"], board=config["board"], board_url=config["board_url"],
                   ranked_at=today, top=config.get("top"), entries=len(entries), models=dict(sorted(models.items(), key=lambda kv: kv[1]["rank"])))
    # Keep the previous date when nothing the page uses has changed.
    if previous and {k: v for k, v in previous.items() if k not in ("ranked_at", "entries")} == \
            {k: v for k, v in ranking.items() if k not in ("ranked_at", "entries")}:
        ranking["ranked_at"], ranking["entries"] = previous["ranked_at"], previous["entries"]
    return ranking, unmatched


def build(config, html, today, previous=None):
    return build_entries(config, board_entries(html, config["board_id"]), today, previous)


def read_bytes(address, attempts=4):
    """GET bytes with retries for rate limits (429), transient server errors, timeouts and network drops.

    Refusals such as 403 are not retried, so a blocked source still fails fast.
    """
    request = urllib.request.Request(address, headers={"User-Agent": "LLM-Pricing-Ranking/1.0 (+https://github.com/peteragility/demo)"})
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                data = response.read(30 * 1024 * 1024 + 1)
                if len(data) > 30 * 1024 * 1024:
                    raise ValueError("Ranking source exceeded the 30 MB limit.")
                return data
        except urllib.error.HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == attempts - 1:
                raise
            wait = int(error.headers.get("Retry-After") or 0) if error.headers else 0
            wait, problem = min(max(wait, 5 * 3 ** attempt), 60), error
        except (urllib.error.URLError, TimeoutError) as error:
            if attempt == attempts - 1:
                raise
            wait, problem = 5 * 3 ** attempt, error
        print(f"Retrying {address} in {wait}s: {problem}", file=sys.stderr)
        time.sleep(wait)


def read_url(address, attempts=4):
    return read_bytes(address, attempts=attempts).decode("utf-8")


def _validate_dataset_rows(config, rows, today):
    """Validate rows from either the HuggingFace Parquet file or the Dataset Viewer JSON API."""
    entries, dates = [], set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid official dataset row.")
        if row.get("category") != "overall":
            continue
        rank = row.get("rank")
        if type(rank) is not int or rank < 1 or not isinstance(row.get("model_name"), str) or not row["model_name"]:
            raise ValueError("Unexpected official dataset model or rank.")
        if rank <= config["top"]:
            pub = row.get("leaderboard_publish_date")
            if isinstance(pub, (dt.date, dt.datetime)):
                pub = pub.isoformat()[:10]
            dates.add(pub)
            entries.append(dict(rank=rank, modelDisplayName=row["model_name"], modelOrganization=row.get("organization") or ""))
    if len(dates) != 1:
        raise ValueError("Official WebDev export has missing or mixed publication dates.")
    published = dates.pop()
    try:
        age = (dt.date.fromisoformat(today) - dt.date.fromisoformat(published)).days
    except (ValueError, TypeError) as error:
        raise ValueError("Invalid official leaderboard publication date.") from error
    # A leaderboard publication is not a daily heartbeat. The official `latest`
    # export can remain unchanged for several days; successful reads are dated
    # separately in the observation. Never accept a future publication or rollback.
    if age < 0:
        raise ValueError("Official WebDev export is future-dated: " + published)
    # Includes the same complete, unique top-50 and model-matching checks as the website.
    build_entries(config, entries, today)
    return entries, published


def parquet_entries(config, today):
    """Arena's own export: static webdev/latest Parquet file directly from HuggingFace Hub CDN.

    Avoids datasets-server.huggingface.co (which frequently returns 502/503/timeouts when busy or
    re-indexing). Uses pyarrow when installed; callers fall back to dataset_entries otherwise.
    """
    if config["board_id"] != "webdev":
        raise ValueError("The official dataset reader is scoped to the WebDev board.")
    url = config.get("parquet_source") or ""
    parsed = urllib.parse.urlparse(url)
    if (parsed.scheme != "https" or parsed.netloc != "huggingface.co"
            or parsed.path != "/datasets/lmarena-ai/leaderboard-dataset/resolve/main/webdev/latest-00000-of-00001.parquet"):
        raise ValueError("Unexpected official leaderboard Parquet URL.")
    try:
        import pyarrow.parquet as pq
    except ImportError as error:
        raise ValueError("pyarrow is not installed for direct Parquet reading.") from error
    raw = read_bytes(url)
    try:
        table = pq.read_table(io.BytesIO(raw), columns=["category", "rank", "model_name", "organization", "leaderboard_publish_date"])
    except Exception as error:
        raise ValueError("Invalid official Parquet dataset: " + str(error)) from error
    return _validate_dataset_rows(config, table.to_pylist(), today)


def dataset_entries(config, today):
    """Arena's own export: webdev/latest, overall only, through the public Dataset Viewer API."""
    if config["board_id"] != "webdev":
        raise ValueError("The official dataset reader is scoped to the WebDev board.")
    base = config["dataset_source"]
    parsed = urllib.parse.urlparse(base)
    query = urllib.parse.parse_qs(parsed.query)
    if (parsed.scheme != "https" or parsed.netloc != "datasets-server.huggingface.co" or parsed.path != "/rows"
            or any(query.get(key) != [value] for key, value in
                   (("dataset", "lmarena-ai/leaderboard-dataset"), ("config", "webdev"), ("split", "latest")))):
        raise ValueError("Unexpected official leaderboard dataset URL.")
    all_rows, overall_seen, offset = [], 0, 0
    for _ in range(20):
        page = json.loads(read_url(base + "&" + urllib.parse.urlencode(dict(offset=offset, length=100))))
        if not isinstance(page, dict):
            raise ValueError("Invalid official dataset response.")
        rows = page.get("rows")
        total = page.get("num_rows_total")
        if page.get("partial") is not False or not isinstance(rows, list) or not rows or type(total) is not int:
            raise ValueError("Incomplete official dataset response.")
        for i, wrapper in enumerate(rows):
            if not isinstance(wrapper, dict) or wrapper.get("row_idx") != offset + i or wrapper.get("truncated_cells"):
                raise ValueError("Missing or truncated official dataset rows.")
            row = wrapper.get("row", {})
            all_rows.append(row)
            if isinstance(row, dict) and row.get("category") == "overall" and type(row.get("rank")) is int and 1 <= row["rank"] <= config["top"]:
                overall_seen += 1
        if overall_seen >= config["top"] or offset + len(rows) >= total:
            break
        offset += len(rows)
    return _validate_dataset_rows(config, all_rows, today)


def discovery(config, today, entries, last_read, error=None):
    """Always check platform sources against the last observed top 50, even during an Arena outage."""
    _, unmatched = rank_models(entries, config["models"])
    result = dict(schema=1, checked_at=today, last_successful_read=last_read,
                  source=config["source"], board_id=config["board_id"],
                  models=[dict(rank=e["rank"], name=e["modelDisplayName"], maker=e.get("modelOrganization", "")) for e in unmatched])
    if error:
        result["error"] = error
    return result


def report(ranking, previous, unmatched, config):
    old = (previous or {}).get("models", {})
    lines = [f"# LLM pricing v2 model order", "", f"{config['board']} on {config['source']}: "
             f"{len(ranking['models'])} priced models ranked of {ranking['entries']} entries.", ""]
    moves = []
    for key, m in ranking["models"].items():
        before = old.get(key, {}).get("rank")
        if before is None:
            moves.append(f"- {m['arena']}: added at #{m['rank']}")
        elif before != m["rank"]:
            moves.append(f"- {m['arena']}: #{before} → #{m['rank']}")
    moves += [f"- {v['arena']}: no longer ranked (hidden)" for k, v in old.items() if k not in ranking["models"]]
    lines += ["## Changes", ""] + (moves or ["No change in the page order."]) + [""]
    if unmatched:
        lines += [f"## In the top {config.get('top')} but not reviewed for the page", "",
                  "List one once a compared platform hosts it: add verified pricing in catalog.json and a pattern in ranking-config.json.", ""]
        lines += [f"- #{e['rank']} {e['modelDisplayName']} ({e.get('modelOrganization', '')})" for e in unmatched]
        lines.append("")
    return "\n".join(lines)


def check(config):
    """Validate the published ranking against the priced models (used by CI on push)."""
    ranking = json.loads(TARGET.read_text())
    data = json.loads((HERE.parent / "v2-data.json").read_text())
    problems = []
    if ranking.get("schema") != 1 or not ranking.get("models"):
        problems.append("Ranking file is empty or has an unknown schema.")
    ranks = [m.get("rank") for m in ranking.get("models", {}).values()]
    if any(not isinstance(r, int) or r < 1 for r in ranks) or len(set(ranks)) != len(ranks):
        problems.append("Ranks must be unique positive integers.")
    for key in ranking.get("models", {}):
        if key not in data["models"]:
            problems.append(key + " is ranked but has no pricing data.")
        if key not in config["models"]:
            problems.append(key + " is ranked but has no pattern in ranking-config.json.")
    missing = [k for k in data["models"] if k not in config["models"]]
    if missing:
        problems.append("No ranking pattern for: " + ", ".join(missing))
    try:
        dt.date.fromisoformat(ranking.get("ranked_at", ""))
    except ValueError:
        problems.append("Invalid ranked_at date.")
    for key, m in ranking.get("models", {}).items():
        try:
            if dt.date.fromisoformat(m.get("since", "")) > dt.date.today() + dt.timedelta(days=1):
                problems.append(key + ": since date is in the future.")
        except ValueError:
            problems.append(key + ": missing or invalid since date.")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Validate v2-ranking.json; fetch nothing.")
    parser.add_argument("--html", type=Path, help="Use a saved leaderboard page instead of fetching it.")
    parser.add_argument("--summary", type=Path, help="Append the Markdown report to this file (e.g. $GITHUB_STEP_SUMMARY).")
    parser.add_argument("--unpriced", type=Path, help="Write the top-N models with no reviewed prices as JSON, for review-sources.py --unpriced.")
    parser.add_argument("--as-of", default=dt.datetime.now(ZoneInfo("Asia/Hong_Kong")).date().isoformat(), help="Run date (default: today in Hong Kong).")
    args = parser.parse_args()
    config = json.loads((HERE / "ranking-config.json").read_text())
    if args.check:
        problems = check(config)
        if problems:
            raise SystemExit("\n".join(problems))
        print("v2-ranking.json matches the priced models.")
        return
    previous = json.loads(TARGET.read_text()) if TARGET.exists() else None
    source, published = config["source"], None
    try:
        if args.html:
            entries = board_entries(args.html.read_text(), config["board_id"])
        else:
            observed = json.loads(OBSERVED.read_text()) if OBSERVED.exists() else {}
            def check_not_older(pub):
                if observed.get("board_id") == config["board_id"] and observed.get("published_at") and pub < observed["published_at"]:
                    raise ValueError("Official WebDev export is older than the last observed publication.")
            dataset_errors = []
            entries = None
            for label, src_key, reader in (
                ("Parquet CDN", "parquet_source", parquet_entries),
                ("Dataset Viewer", "dataset_source", dataset_entries),
            ):
                if not config.get(src_key):
                    continue
                try:
                    cand_entries, cand_published = reader(config, args.as_of)
                    check_not_older(cand_published)
                    entries, published, source = cand_entries, cand_published, config[src_key]
                    break
                except (ValueError, OSError) as err:
                    dataset_errors.append(f"{label}: {err}")
            if entries is None:
                try:
                    entries = board_entries(read_url(config["source"]), config["board_id"])
                except (ValueError, OSError) as website_error:
                    raise ValueError(f"Official dataset ({'; '.join(dataset_errors)}); Arena website: {website_error}") from website_error
        ranking, unmatched = build_entries(config, entries, args.as_of, previous)
    except (ValueError, OSError) as error:
        observed = json.loads(OBSERVED.read_text()) if OBSERVED.exists() else {}
        entries = observed.get("entries", []) if observed.get("board_id") == config["board_id"] else []
        if args.unpriced:
            args.unpriced.write_text(json.dumps(discovery(config, args.as_of, entries, observed.get("checked_at"), str(error)), ensure_ascii=False, indent=1) + "\n")
        if args.summary:
            with args.summary.open("a") as summary:
                summary.write("\n## Arena ranking could not be checked\n\n" + str(error) + "\n")
        print("Ranking not updated: " + str(error), file=sys.stderr)
        sys.exit(1)
    text = report(ranking, previous, unmatched, config)
    text += f"\nRead from: {source}" + (f" (published {published})" if published else "") + "\n"
    print(text)
    entries = [e for e in entries if e["rank"] <= config["top"]]
    OBSERVED.write_text(json.dumps(dict(schema=1, checked_at=args.as_of, source=source, published_at=published,
                                       board_id=config["board_id"], entries=entries), ensure_ascii=False, indent=1) + "\n")
    if args.unpriced:
        status = discovery(config, args.as_of, entries, args.as_of)
        status.update(source=source, published_at=published)
        args.unpriced.write_text(json.dumps(status, ensure_ascii=False, indent=1) + "\n")
    if args.summary:
        with open(args.summary, "a") as summary:
            summary.write(text + "\n")
    if ranking != previous:
        TARGET.write_text(json.dumps(ranking, ensure_ascii=False, indent=1) + "\n")
        print("Wrote " + TARGET.name)


if __name__ == "__main__":
    main()
