import copy
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from hotspot.adapters import Client, FetchError, collect, feed_items
from hotspot.common import InputError, canonical_url
from hotspot.report import markdown
from hotspot.workflow import build_review, pick_ranked


CONFIG = tomllib.loads((Path(__file__).resolve().parents[1] / "config/sources.toml").read_text(encoding="utf-8"))


def fixture():
    return {
        "as_of": "2026-12-05", "gaps": [],
        "evidence": [
            {"id": "origin", "role": "primary", "url": "https://speaker.example/news", "title": "发布会文字摘要",
             "origin": "Speaker", "note": "该活动发布新产品。", "published_on": "2026-12-04"},
            {"id": "wire", "role": "independent", "url": "https://wire.example/story", "title": "记者现场报道",
             "origin": "Wire", "note": "记者独立核实发布会。", "published_on": "2026-12-04"},
        ],
        "events": [{"id": "event", "title": "产品发布", "background": "官方发布会。", "impact": "standard",
                    "occurred_on": "2026-12-04", "reported_on": "2026-12-04", "heat_evidence_ids": [],
                    "claims": [{"text": "公司发布新产品。", "evidence_ids": ["origin"]}]}],
        "sources": [],
        "topics": [{"id": "topic", "event_id": "event", "source_id": None, "title": "这款产品解决了什么问题？",
                    "angle": "讲新产品如何工作。", "why_now": "从发布会寻找示例。", "points": ["独立观点"],
                    "next_action": "先核实原片。", "minutes": 5, "format": "undecided", "clip": None,
                    "search": [{"platform": name, "state": "not_found", "queries": ["产品发布"]}
                               for name in ("youtube", "x", "official")],
                    "competition": {"state": "unknown", "note": "结果覆盖不足。", "queries": ["产品"], "evidence_ids": []},
                    "ratings": {"information_gap": {"level": 2, "reason": "官方文档说明用途。", "evidence_ids": ["origin"]}}}],
    }


def attach(data, platform, url, rights="pending"):
    data["sources"].append({"id": "source", "platform": platform, "url": url, "title": "官方原片", "publisher": "Speaker",
                            "published_on": "2026-10-14", "summary": "讲解如何使用。", "relationship": "此前原片近期有现实关联。",
                            "captions": "available", "rights": rights, "access": "confirmed", "rights_or_access_note": "官方提供下载说明。",
                            "evidence_ids": ["origin"]})
    data["topics"][0].update(source_id="source", format="whole")
    next(item for item in data["topics"][0]["search"] if item["platform"] == platform)["state"] = "found"


class WorkflowTests(unittest.TestCase):
    def test_missing_source_is_reviewable_with_unknown_metrics(self):
        data = fixture()
        review = build_review(data, CONFIG)
        self.assertEqual(review["top_ids"], ["topic"])
        topic = review["topics"][0]
        self.assertEqual(topic["readiness"]["blockers"], ["待找素材"])
        self.assertEqual(topic["score"]["points"], 20)
        self.assertIsNone(topic["score"]["breakdown"]["audience"]["points"])
        self.assertIn("片段起止 未知", markdown(review))

    def test_high_impact_needs_two_independent_origins(self):
        data = fixture()
        data["events"][0]["impact"] = "high"
        self.assertEqual(build_review(data, CONFIG)["top_ids"], [])
        data["events"][0]["claims"][0]["evidence_ids"].append("wire")
        data["evidence"][1]["origin"] = " Speaker "
        self.assertEqual(build_review(data, CONFIG)["top_ids"], [])
        data["evidence"][1]["origin"] = "Wire"
        self.assertEqual(build_review(data, CONFIG)["top_ids"], ["topic"])
        data["events"][0]["claims"][0]["conflict"] = True
        self.assertEqual(build_review(data, CONFIG)["events"]["event"]["verification"], "conflict")

    def test_x_only_old_source_remains_rankable_but_not_ready(self):
        data = fixture()
        attach(data, "x", "https://twitter.com/author/status/12345?s=20")
        review = build_review(data, CONFIG)
        self.assertEqual(review["top_ids"], ["topic"])
        self.assertIn("待核授权", review["topics"][0]["readiness"]["blockers"])
        self.assertIn("待本地文件接入", review["topics"][0]["readiness"]["blockers"])
        self.assertEqual(review["sources"]["source"]["url"], "https://x.com/i/status/12345")

    def test_same_source_multiple_topics_and_deterministic_output(self):
        data = fixture()
        attach(data, "youtube", "https://youtu.be/Q4zmoZfJdEs?t=20", "confirmed")
        data["topics"].append({**copy.deepcopy(data["topics"][0]), "id": "topic-2", "format": "excerpt"})
        first = build_review(data, CONFIG)
        self.assertEqual(first, build_review(data, CONFIG))
        self.assertTrue(first["topics"][0]["readiness"]["ready_for_handoff"])
        self.assertFalse(first["topics"][1]["readiness"]["ready_for_handoff"])
        data["sources"].append({**data["sources"][0], "id": "duplicate", "url": "https://www.youtube.com/watch?v=Q4zmoZfJdEs"})
        with self.assertRaisesRegex(InputError, "Duplicate video"):
            build_review(data, CONFIG)

    def test_replay_rejects_future_evidence(self):
        data = fixture()
        data["mode"] = "replay"
        data["evidence"][0]["published_on"] = "2026-12-06"
        with self.assertRaisesRegex(InputError, "after report date"):
            build_review(data, CONFIG)

    def test_explicit_window_excludes_old_events_unless_resurfaced(self):
        data = fixture()
        data["window_start"] = "2026-12-05"
        self.assertEqual(build_review(data, CONFIG)["top_ids"], [])
        data["evidence"][1]["published_on"] = "2026-12-05"
        data["events"][0]["revival_evidence_ids"] = ["wire"]
        review = build_review(data, CONFIG)
        self.assertEqual(review["top_ids"], ["topic"])
        self.assertEqual(review["events"]["event"]["window_state"], "resurfaced")

    def test_replay_and_out_of_window_candidates_cannot_be_handed_off(self):
        data = fixture()
        attach(data, "youtube", "https://youtu.be/Q4zmoZfJdEs", "confirmed")
        data["mode"] = "replay"
        replay = build_review(data, CONFIG)
        self.assertEqual(replay["top_ids"], ["topic"])
        self.assertFalse(replay["topics"][0]["readiness"]["ready_for_handoff"])
        data["mode"] = "live"
        data["window_start"] = data["as_of"]
        for date in ("2026-12-04", None):
            with self.subTest(date=date):
                data["events"][0].update(occurred_on=date, reported_on=date)
                review = build_review(data, CONFIG)
                self.assertEqual(review["top_ids"], [])
                self.assertFalse(review["topics"][0]["readiness"]["ready_for_handoff"])

    def test_replay_requires_dated_source_even_when_claim_is_dated(self):
        data = fixture()
        data["mode"] = "replay"
        attach(data, "youtube", "https://youtu.be/Q4zmoZfJdEs")
        data["sources"][0]["published_on"] = None
        with self.assertRaisesRegex(InputError, "published_on"):
            build_review(data, CONFIG)

    def test_competition_and_api_metadata_cannot_revive_old_story(self):
        data = fixture()
        data["window_start"] = data["as_of"]
        data["events"][0]["revival_evidence_ids"] = ["wire"]
        for role in ("sample", "youtube_api"):
            with self.subTest(role=role):
                data["evidence"][1].update(published_on=data["as_of"], role=role)
                self.assertEqual(build_review(data, CONFIG)["top_ids"], [])

    def test_source_requires_a_real_video_or_post_id(self):
        for platform, url in [("youtube", "https://www.youtube.com/watch?v=oops"),
                              ("x", "https://x.com/i/status/not-a-post")]:
            with self.subTest(platform=platform):
                data = fixture()
                attach(data, platform, url)
                with self.assertRaisesRegex(InputError, "URL"):
                    build_review(data, CONFIG)

    def test_excerpt_must_fit_the_actual_source_duration(self):
        data = fixture()
        attach(data, "youtube", "https://youtu.be/Q4zmoZfJdEs")
        data["sources"][0]["duration_seconds"] = 40
        clip = {"start_seconds": 10, "end_seconds": 41, "evidence_ids": ["origin"]}
        data["topics"][0].update(format="excerpt", clip=clip)
        with self.assertRaisesRegex(InputError, "duration"):
            build_review(data, CONFIG)
        clip["end_seconds"] = 40
        self.assertEqual(build_review(data, CONFIG)["top_ids"], ["topic"])

    def test_shortlist_follows_rank_uses_real_duration_and_allows_missing_source(self):
        data = fixture()
        other = {**copy.deepcopy(data["topics"][0]), "id": "no-source", "title": "另一个候选", "ratings": {}}
        attach(data, "youtube", "https://youtu.be/Q4zmoZfJdEs?t=15")
        data["sources"][0]["duration_seconds"] = 1182
        data["topics"][0].update(title="实测|对比", minutes=5)
        data["topics"].insert(0, other)
        review = build_review(data, CONFIG)
        self.assertEqual(review["top_ids"], ["topic", "no-source"])
        summary = markdown(review).split("## Top 选题")[0]
        self.assertLess(summary.index("实测"), summary.index("另一个候选"))
        self.assertIn(r"实测\|对比", summary)
        self.assertIn("https://www.youtube.com/watch?v=Q4zmoZfJdEs", summary)
        self.assertIn("19:42", summary)
        self.assertIn("待找素材", summary)

    def test_pick_rank_uses_saved_shortlist_and_does_not_change_replay(self):
        data = fixture()
        other = {**copy.deepcopy(data["topics"][0]), "id": "no-source", "ratings": {}}
        attach(data, "youtube", "https://youtu.be/Q4zmoZfJdEs?t=20", "confirmed")
        data["topics"].append(other)
        review = build_review(data, CONFIG)
        review["topics"].reverse()
        review["mode"] = "replay"  # Older saved file with no explicit replay blocker.
        before = copy.deepcopy(review)
        first = pick_ranked(review, 1)
        self.assertEqual(first["topic_id"], "topic")
        self.assertEqual(first["source"]["url"], "https://www.youtube.com/watch?v=Q4zmoZfJdEs")
        self.assertEqual(first["verified_claims"][0]["urls"], ["https://speaker.example/news"])
        self.assertTrue(first["blockers"])
        self.assertIsNone(pick_ranked(review, 2)["source"])
        self.assertEqual(review, before)
        for rank in [-1, 0, 3]:
            with self.assertRaises(InputError):
                pick_ranked(review, rank)

    def test_unavailable_platform_needs_no_invented_query(self):
        data = fixture()
        check = data["topics"][0]["search"][1]
        check.update(state="unavailable", queries=[])
        self.assertNotIn("已查 X", markdown(build_review(data, CONFIG)))
        check.update(state="not_found")
        with self.assertRaisesRegex(InputError, "queries"):
            build_review(data, CONFIG)

    def test_rejects_unobserved_competition_and_api_derived_score(self):
        data = fixture()
        data["topics"][0]["competition"]["state"] = "sampled"
        with self.assertRaisesRegex(InputError, "sample needs"):
            build_review(data, CONFIG)
        data = fixture()
        data["evidence"][0]["role"] = "youtube_api"
        with self.assertRaisesRegex(InputError, "scoring evidence"):
            build_review(data, CONFIG)


class ProviderTests(unittest.TestCase):
    def test_feed_parses_explicit_offset_and_preserves_raw_metrics(self):
        body = b'<rss xmlns:ht="urn:trends"><channel><item><title>Example</title><link>https://example.com</link><pubDate>Sat, 05 Dec 2026 20:30:00 -0800</pubDate><ht:approx_traffic>1,000+</ht:approx_traffic></item></channel></rss>'
        self.assertEqual(feed_items(body, 2)[0]["published_at"], "2026-12-05T20:30:00-08:00")
        self.assertEqual(feed_items(body, 2)[0]["metric"], "1,000+")
        self.assertEqual(canonical_url("https://example.com/p?a=1&utm_source=news"), "https://example.com/p?a=1")

    def test_429_does_not_loop_or_log_credential(self):
        client = Client(CONFIG["run"])
        url = "https://example.com/?key=example-not-a-secret"
        response = HTTPError(url, 429, "Too Many Requests", {"Retry-After": "30"}, None)
        with patch("hotspot.adapters.urlopen", side_effect=response) as request:
            with self.assertRaisesRegex(FetchError, "^HTTP 429$"):
                client.get(url)
        request.assert_called_once()

    def test_collect_dedupes_observations_and_reuses_cache(self):
        config = {**CONFIG, "sources": [item for item in CONFIG["sources"] if item["kind"] == "feed"]}
        entries = [{"title": "Item", "url": "https://example.com/a?utm_source=feed", "published_at": None, "metric": None}]
        with tempfile.TemporaryDirectory() as directory, patch("hotspot.adapters.get_entries", return_value=entries) as fetch:
            first = collect(config, Path(directory))
            second = collect(config, Path(directory))
        self.assertEqual(len(first["signals"]), 1)
        self.assertEqual(len(second["signals"][0]["observations"]), len(config["sources"]))
        self.assertEqual(fetch.call_count, len(config["sources"]))
        self.assertTrue(all(item["status"] == "cached" for item in second["providers"]))
