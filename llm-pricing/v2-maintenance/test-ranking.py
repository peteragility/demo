#!/usr/bin/env python3
import importlib.util
import copy
import io
import json
from pathlib import Path
import unittest
import tempfile
import urllib.error
from unittest.mock import patch
from contextlib import redirect_stderr, redirect_stdout

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("update_ranking", HERE / "update-ranking.py")
ranking = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ranking)
CONFIG = json.loads((HERE / "ranking-config.json").read_text())


def page(entries, board_id=CONFIG["board_id"]):
    """A leaderboard page with its data split across Next.js flight chunks, as served."""
    flight = '40:["$","$L43",null,' + json.dumps({"pills": [{"id": "other", "entries": []}, {"id": board_id, "entries": entries}]}) + "]"
    escaped = json.dumps(flight)[1:-1]
    half = len(escaped) // 2
    while escaped[half - 1] == "\\":
        half += 1
    return "".join(f'<script>self.__next_f.push([1,"{part}"])</script>' for part in (escaped[:half], escaped[half:]))


def entry(rank, name):
    return {"rank": rank, "modelDisplayName": name, "modelOrganization": "x"}


def dataset_page(category="overall", offset=0, published="2026-10-13"):
    return dict(partial=False, num_rows_total=offset + 50, rows=[dict(row_idx=offset+n-1, truncated_cells=[],
        row=dict(rank=n, model_name="Kimi K3" if n == 30 else f"Unpriced model {n}", organization="x",
                 category=category, leaderboard_publish_date=published)) for n in range(1, 51)])


class RankingTests(unittest.TestCase):
    def test_official_export_selects_overall_and_paginates(self):
        first = dataset_page(category="frontend")
        first["num_rows_total"] = 100
        second = dataset_page(offset=50)
        with patch.object(ranking, "read_url", side_effect=[json.dumps(first), json.dumps(second)]) as read:
            entries, published = ranking.dataset_entries(CONFIG, "2026-10-14")
        self.assertEqual(published, "2026-10-13")
        self.assertEqual(len(entries), 50)
        self.assertEqual(entries[29]["modelDisplayName"], "Kimi K3")
        self.assertIn("offset=50", read.call_args_list[1].args[0])

    def test_future_invalid_partial_or_ambiguous_exports_are_rejected(self):
        valid = dataset_page()
        bad = [dataset_page(published="not-a-date"), dataset_page(published="2026-10-15"),
               dataset_page(category="coding"), dict(valid, partial=True), []]
        mixed = copy.deepcopy(valid); mixed["rows"][0]["row"]["leaderboard_publish_date"] = "2026-10-12"; bad.append(mixed)
        truncated = copy.deepcopy(valid); truncated["rows"][0]["truncated_cells"] = ["model_name"]; bad.append(truncated)
        duplicate = copy.deepcopy(valid); duplicate["rows"][-1]["row"]["rank"] = 1; bad.append(duplicate)
        short = copy.deepcopy(valid); short["rows"].pop(); short["num_rows_total"] = 49; bad.append(short)
        for page_data in bad:
            with self.subTest(data=page_data if not isinstance(page_data, dict) else page_data.get("partial")):
                with patch.object(ranking, "read_url", return_value=json.dumps(page_data)), self.assertRaises(ValueError):
                    ranking.dataset_entries(CONFIG, "2026-10-14")
        wrong = dict(CONFIG, dataset_source=CONFIG["dataset_source"].replace("config=webdev", "config=agent"))
        with self.assertRaisesRegex(ValueError, "Unexpected official"):
            ranking.dataset_entries(wrong, "2026-10-14")

    def test_latest_publication_does_not_expire_between_publisher_updates(self):
        # Arena's live WebDev page and latest export both still published Oct 13
        # on Oct 16. A successful daily read must not become an outage on day 3.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target, observed, unpriced = [root/n for n in ("ranking.json", "observed.json", "unpriced.json")]
            entries = [entry(n, "Kimi K3" if n == 30 else f"Unpriced model {n}") for n in range(1, 51)]
            previous, _ = ranking.build_entries(CONFIG, entries, "2026-10-14")
            target.write_text(json.dumps(previous))
            observed.write_text(json.dumps(dict(board_id="webdev", published_at="2026-10-13",
                                               checked_at="2026-10-15", entries=entries)))
            with patch.object(ranking, "TARGET", target), patch.object(ranking, "OBSERVED", observed), patch.object(
                ranking, "parquet_entries", side_effect=ValueError("pyarrow unavailable")), patch.object(
                ranking, "read_url", return_value=json.dumps(dataset_page())) as read, patch.object(ranking.sys, "argv", [
                    "update-ranking.py", "--unpriced", str(unpriced), "--as-of", "2026-10-16"]), redirect_stdout(io.StringIO()):
                ranking.main()
            self.assertEqual(read.call_count, 1, "A valid latest export does not require the blocked website")
            status = json.loads(unpriced.read_text())
            self.assertNotIn("error", status)
            self.assertEqual(status["published_at"], "2026-10-13")
            self.assertEqual(status["last_successful_read"], "2026-10-16")
            self.assertEqual(json.loads(observed.read_text())["checked_at"], "2026-10-16")
            self.assertEqual(json.loads(target.read_text()), previous, "Unchanged ranks retain their order-change date")

    def test_export_restores_fresh_discovery_without_using_blocked_website(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target, observed, unpriced = [root/n for n in ("ranking.json", "observed.json", "unpriced.json")]
            with patch.object(ranking, "TARGET", target), patch.object(ranking, "OBSERVED", observed), patch.object(
                ranking, "parquet_entries", side_effect=ValueError("pyarrow unavailable")), patch.object(
                ranking, "read_url", return_value=json.dumps(dataset_page())) as read, patch.object(ranking.sys, "argv", [
                    "update-ranking.py", "--unpriced", str(unpriced), "--as-of", "2026-10-14"]), redirect_stdout(io.StringIO()):
                ranking.main()
            self.assertEqual(read.call_count, 1)
            self.assertTrue(read.call_args.args[0].startswith("https://datasets-server.huggingface.co/rows?"))
            status = json.loads(unpriced.read_text())
            self.assertNotIn("error", status)
            self.assertEqual(status["published_at"], "2026-10-13")
            self.assertEqual(status["last_successful_read"], "2026-10-14")
            self.assertTrue(status["models"])

    def test_older_export_cannot_replace_a_newer_observation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target, observed, unpriced = [root/n for n in ("ranking.json", "observed.json", "unpriced.json")]
            observed.write_text(json.dumps(dict(board_id="webdev", published_at="2026-10-14", checked_at="2026-10-14", entries=[])))
            with patch.object(ranking, "TARGET", target), patch.object(ranking, "OBSERVED", observed), patch.object(
                ranking, "parquet_entries", side_effect=ValueError("pyarrow unavailable")), patch.object(
                ranking, "read_url", side_effect=[json.dumps(dataset_page()), OSError("HTTP 403")]), patch.object(ranking.sys, "argv", [
                    "update-ranking.py", "--unpriced", str(unpriced), "--as-of", "2026-10-14"]):
                with self.assertRaises(SystemExit):
                    ranking.main()
            self.assertFalse(target.exists())
            self.assertIn("older than the last", json.loads(unpriced.read_text())["error"])

    def test_dataset_failure_can_use_a_valid_public_website_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target, observed, unpriced = [root/n for n in ("ranking.json", "observed.json", "unpriced.json")]
            entries = [entry(n, "Kimi K3" if n == 30 else f"Unpriced model {n}") for n in range(1, 51)]
            with patch.object(ranking, "TARGET", target), patch.object(ranking, "OBSERVED", observed), patch.object(
                ranking, "parquet_entries", side_effect=OSError("CDN unavailable")), patch.object(
                ranking, "read_url", side_effect=[OSError("Dataset unavailable"), page(entries)]), patch.object(ranking.sys, "argv", [
                    "update-ranking.py", "--unpriced", str(unpriced), "--as-of", "2026-10-14"]), redirect_stdout(io.StringIO()):
                ranking.main()
            status = json.loads(unpriced.read_text())
            self.assertNotIn("error", status)
            self.assertEqual(status["source"], CONFIG["source"])

    def test_parquet_cdn_avoids_flaky_dataset_viewer_and_validates_url(self):
        entries = [entry(n, "Kimi K3" if n == 30 else f"Unpriced model {n}") for n in range(1, 51)]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target, observed, unpriced = [root/n for n in ("ranking.json", "observed.json", "unpriced.json")]
            with patch.object(ranking, "TARGET", target), patch.object(ranking, "OBSERVED", observed), patch.object(
                ranking, "parquet_entries", return_value=(entries, "2026-10-13")) as pq_read, patch.object(
                ranking, "read_url", side_effect=AssertionError("datasets-server should not be called when Parquet CDN succeeds")), patch.object(
                ranking.sys, "argv", ["update-ranking.py", "--unpriced", str(unpriced), "--as-of", "2026-10-14"]), redirect_stdout(io.StringIO()):
                ranking.main()
            self.assertEqual(pq_read.call_count, 1)
            status = json.loads(unpriced.read_text())
            self.assertNotIn("error", status)
            self.assertEqual(status["source"], CONFIG["parquet_source"])
            self.assertEqual(status["published_at"], "2026-10-13")
        wrong = dict(CONFIG, parquet_source="https://evil.example/latest.parquet")
        with self.assertRaisesRegex(ValueError, "Unexpected official"):
            ranking.parquet_entries(wrong, "2026-10-14")
        try:
            import pyarrow as pa
            import pyarrow.parquet as pq
        except ImportError:
            return
        rows = [dict(category="frontend", rank=1, model_name="Other", organization="y", leaderboard_publish_date="2026-10-13")] + [
            dict(category="overall", rank=n, model_name="Kimi K3" if n == 30 else f"Unpriced model {n}",
                 organization="x", leaderboard_publish_date="2026-10-13") for n in range(1, 51)]
        buf = io.BytesIO()
        pq.write_table(pa.Table.from_pylist(rows), buf)
        with patch.object(ranking, "read_bytes", return_value=buf.getvalue()):
            parsed_entries, pub = ranking.parquet_entries(CONFIG, "2026-10-14")
        self.assertEqual((len(parsed_entries), pub, parsed_entries[29]["modelDisplayName"]), (50, "2026-10-13", "Kimi K3"))
    def test_failed_read_keeps_ranking_and_reports_detection_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target, unpriced, summary = root / "ranking.json", root / "unpriced.json", root / "summary.md"
            target.write_text('{"ranked_at":"2026-10-09","models":{}}')
            original = target.read_text()
            with patch.object(ranking, "TARGET", target), patch.object(ranking.sys, "argv", [
                "update-ranking.py", "--unpriced", str(unpriced), "--summary", str(summary)]), patch.object(
                    ranking.urllib.request, "urlopen", side_effect=urllib.error.HTTPError(CONFIG["source"], 403, "Forbidden", {}, None)):
                with self.assertRaises(SystemExit) as stopped:
                    ranking.main()
                self.assertEqual(stopped.exception.code, 1)
            self.assertEqual(target.read_text(), original)
            self.assertIn("403", json.loads(unpriced.read_text())["error"])
            self.assertTrue(json.loads(unpriced.read_text())["models"], "Cached candidates remain available during an outage")
            self.assertIn("Arena ranking could not be checked", summary.read_text())

    def test_brief_server_errors_are_retried_and_refusals_are_not(self):
        errors = []
        def failure(code, reason):
            errors.append(urllib.error.HTTPError(CONFIG["source"], code, reason, {}, None))
            return errors[-1]
        try:
            with redirect_stderr(io.StringIO()):
                with patch.object(ranking.time, "sleep") as wait, patch.object(ranking.urllib.request, "urlopen", side_effect=[
                        failure(503, "Service Temporarily Unavailable"), TimeoutError("The read operation timed out"), io.BytesIO(b"ok")]) as fetch:
                    self.assertEqual(ranking.read_url(CONFIG["source"]), "ok")
                self.assertEqual((fetch.call_count, [c.args[0] for c in wait.call_args_list]), (3, [5, 15]))
                with patch.object(ranking.time, "sleep"), patch.object(ranking.urllib.request, "urlopen", side_effect=[
                        failure(503, "Service Temporarily Unavailable") for _ in range(4)]) as fetch, self.assertRaises(urllib.error.HTTPError):
                    ranking.read_url(CONFIG["source"])
                self.assertEqual(fetch.call_count, 4, "a lasting outage still fails")
                with patch.object(ranking.time, "sleep") as wait, patch.object(
                        ranking.urllib.request, "urlopen", side_effect=failure(403, "Forbidden")) as fetch, self.assertRaises(urllib.error.HTTPError):
                    ranking.read_url(CONFIG["source"])
                self.assertEqual((fetch.call_count, wait.call_count), (1, 0), "a 403 is not retried")
        finally:
            for error in errors:
                error.close()

    def test_entries_are_read_from_split_flight_data(self):
        entries = ranking.board_entries(page([entry(1, "Claude Fable 5.1 (Max)")]), CONFIG["board_id"])
        self.assertEqual(entries[0]["modelDisplayName"], "Claude Fable 5.1 (Max)")

    def test_each_model_takes_its_best_rank_and_versions_do_not_collide(self):
        entries = [entry(2, "Claude Opus 5.5 (High)"), entry(7, "Claude Opus 5 (High)"), entry(9, "Claude Opus 5 (Max)"),
                   entry(48, "Inkling Small"), entry(49, "Inkling"), entry(17, "Deepseek V4.1 Flash (Max)"), entry(30, "GPT 5.5")]
        models, unmatched = ranking.rank_models(entries, CONFIG["models"])
        self.assertEqual(models["anthropic/claude-opus-5.5"]["rank"], 2)
        self.assertEqual(models["anthropic/claude-opus-5"]["rank"], 7)
        self.assertEqual(models["tml/inkling"]["rank"], 49)
        self.assertEqual(models["deepseek/deepseek-v4.1-flash"]["rank"], 17)
        self.assertNotIn("deepseek/deepseek-v4-flash", models)
        self.assertEqual([e["modelDisplayName"] for e in unmatched], ["Inkling Small"])

    def test_a_numbered_successor_is_its_own_model_not_the_original(self):
        # Arena's "Inkling 2 Small" is a different model from the reviewed Inkling; from 8 Nov 2026 the
        # loose pattern put the original model's 975B card and prices under that name.
        entries = [entry(31, "Inkling 2 Small"), entry(44, "GLM-5.2 (Max)"), entry(50, "Inkling 2 Mini")]
        models, unmatched = ranking.rank_models(entries, CONFIG["models"])
        self.assertEqual(models["tml/inkling-2-small"], {"rank": 31, "arena": "Inkling 2 Small"})
        self.assertNotIn("tml/inkling", models, "the original Inkling is not in the list")
        self.assertNotIn("zai/glm-5.3", models, "a sibling version does not match")
        self.assertEqual([e["modelDisplayName"] for e in unmatched], ["Inkling 2 Mini"])
        alone, _ = ranking.rank_models([entry(31, "Inkling 2 Small")], {"tml/inkling": CONFIG["models"]["tml/inkling"]})
        self.assertEqual(alone, {}, "the original's pattern alone does not claim the successor")

    def test_a_point_release_or_another_flash_is_not_the_reviewed_model(self):
        # "MiniMax-M3.1-Flash" took the MiniMax M3 row from 21 Oct 2026, and "Muse Ember 1.1 (Max)" took the
        # Muse Ember 1.0 row from 10 Dec 2026; each newer model needs its own reviewed prices.
        patterns = {k: CONFIG["models"][k] for k in ("minimax/minimax-m3", "meta/muse-ember", "meta/muse-ember-1.1")}
        models, unmatched = ranking.rank_models(
            [entry(29, "Muse Ember 1.1 (Max)"), entry(41, "Muse Ember (Max)"), entry(48, "Muse Ember 1.0 (High)"),
             entry(50, "MiniMax-M3.1-Flash"), entry(37, "MiniMax-M3"), entry(45, "MiniMax-M3.2")], patterns)
        self.assertEqual(models["meta/muse-ember-1.1"], {"rank": 29, "arena": "Muse Ember 1.1 (Max)"})
        self.assertEqual(models["meta/muse-ember"], {"rank": 41, "arena": "Muse Ember (Max)"}, "an unversioned name stays the 1.0 offer")
        self.assertEqual(models["minimax/minimax-m3"], {"rank": 37, "arena": "MiniMax-M3"})
        self.assertEqual(sorted(e["modelDisplayName"] for e in unmatched), ["MiniMax-M3.1-Flash", "MiniMax-M3.2"])

    def test_an_entry_matching_two_models_is_an_error(self):
        with self.assertRaises(ValueError):
            ranking.rank_models([entry(1, "Claude Opus 5")], {"a": "^claude opus", "b": "^claude"})

    def test_a_short_or_missing_board_never_reorders_the_page(self):
        with self.assertRaises(ValueError):
            ranking.build(CONFIG, page([entry(1, "Claude Fable 5.1")]), "2026-10-03")
        with self.assertRaises(ValueError):
            ranking.board_entries(page([entry(1, "Claude Fable 5.1")], "renamed"), "best-overall-agents")

    def test_unchanged_order_keeps_the_previous_date(self):
        entries = [entry(n, "Kimi K3 (Max)" if n == 30 else f"Unpriced model {n}") for n in range(1, 51)]
        first, _ = ranking.build(CONFIG, page(entries), "2026-10-03")
        again, _ = ranking.build(CONFIG, page(entries), "2026-10-04", first)
        self.assertEqual(again, first)
        moved = [entry(n, "Kimi K3 (Max)" if n == 26 else f"Unpriced model {n}") for n in range(1, 51)]
        later, _ = ranking.build(CONFIG, page(moved), "2026-10-05", first)
        self.assertEqual((later["ranked_at"], later["models"]["moonshot/kimi-k3"]["rank"]), ("2026-10-05", 26))

    def test_a_model_keeps_its_join_date_and_a_newcomer_gets_today(self):
        entries = [dict(rank=i, modelDisplayName=f"Unpriced model {i}", modelOrganization="x") for i in range(1, 51)]
        entries[0] = dict(rank=1, modelDisplayName="Claude Opus 5.5 (Max)", modelOrganization="anthropic")
        first, _ = ranking.build_entries(CONFIG, entries, "2026-12-01")
        self.assertEqual(first["models"]["anthropic/claude-opus-5.5"]["since"], "2026-12-01")
        entries[1] = dict(rank=2, modelDisplayName="Claude Fable 5.2 (xHigh)", modelOrganization="anthropic")
        second, _ = ranking.build_entries(CONFIG, entries, "2026-12-20", first)
        self.assertEqual(second["models"]["anthropic/claude-opus-5.5"]["since"], "2026-12-01", "A listed model keeps the day it joined")
        self.assertEqual(second["models"]["anthropic/claude-fable-5.2"]["since"], "2026-12-20", "A newcomer joins today")

    def test_partial_or_duplicate_top50_is_rejected(self):
        full = [entry(n, "Kimi K3" if n == 30 else f"Unpriced model {n}") for n in range(1, 51)]
        for entries in (full[:-1], full[:8] + full[9:], full[:-1] + [full[0]]):
            with self.assertRaisesRegex(ValueError, "Incomplete or duplicate"):
                ranking.build(CONFIG, page(entries), "2026-10-14")

    def test_successful_unchanged_read_advances_observation_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target, observed, unpriced, html = [root / n for n in ("ranking.json", "observed.json", "unpriced.json", "page.html")]
            entries = [entry(n, "Kimi K3" if n == 30 else f"Unpriced model {n}") for n in range(1, 51)]
            first, _ = ranking.build(CONFIG, page(entries), "2026-10-13")
            target.write_text(json.dumps(first));html.write_text(page(entries))
            with patch.object(ranking, "TARGET", target), patch.object(ranking, "OBSERVED", observed), patch.object(ranking.sys, "argv", [
                "update-ranking.py", "--html", str(html), "--unpriced", str(unpriced), "--as-of", "2026-10-14"]):
                ranking.main()
            self.assertEqual(json.loads(target.read_text())["ranked_at"], "2026-10-13")
            self.assertEqual(json.loads(observed.read_text())["checked_at"], "2026-10-14")
            self.assertEqual(json.loads(unpriced.read_text())["last_successful_read"], "2026-10-14")


if __name__ == "__main__":
    unittest.main()
