from __future__ import annotations

import unittest
from argparse import Namespace
from unittest.mock import patch

from ai_news.cli import summarize_daily_candidates
from ai_news.db import (
    deduplicate_local_events,
    diverse_top_items,
    report_window,
    same_story,
    source_group,
)
from ai_news.fetchers.last30days import (
    normalize_queries,
    parse_last30days_results,
    passes_quality_floor,
)
from ai_news.llm import SUMMARY_PROMPT_VERSION
from ai_news.models import NewsItem, Source
from ai_news.render import display_url
from ai_news.score import ranking_score


def make_item(
    item_id: str,
    source_id: str,
    title: str,
    *,
    score: float = 0.0,
    importance: float | None = None,
    url: str | None = None,
    metadata: dict | None = None,
) -> NewsItem:
    item_url = url or f"https://example.com/{item_id}"
    return NewsItem(
        id=item_id,
        source_id=source_id,
        source_name=source_id,
        title=title,
        url=item_url,
        canonical_url=item_url,
        published_at="2026-07-18T00:00:00+00:00",
        fetched_at="2026-07-18T00:00:00+00:00",
        score=score,
        importance=importance,
        metadata=metadata or {},
    )


class QualityTests(unittest.TestCase):
    def test_daily_candidates_can_render_fewer_than_top_n(self) -> None:
        items = [
            make_item(
                f"candidate-{index}",
                f"source-{index}",
                f"Candidate {index}",
                importance=4.0,
            )
            for index in range(3)
        ]
        for item in items:
            item.neutral_title = item.title
            item.summary = "Summary"
            item.is_ai_related = True
            item.metadata = {"summary_prompt_version": SUMMARY_PROMPT_VERSION}

        class FakeDatabase:
            def daily_candidates(self, report_date, lookback_days, **kwargs):
                return items

            def prior_report_items(self, report_date, days=14):
                return []

        args = Namespace(
            top_n=10,
            max_per_source=3,
            lookback_days=3,
            limit=40,
            min_importance=3.0,
        )
        with patch("ai_news.cli.llm_available", return_value=True):
            selected = summarize_daily_candidates(FakeDatabase(), "2026-08-03", args)

        self.assertEqual(
            [item.id for item in selected],
            ["candidate-0", "candidate-1", "candidate-2"],
        )

    def test_ranking_score_is_a_ten_point_score(self) -> None:
        item = make_item("rank", "source", "Ranked item", score=8.0, importance=4.5)
        self.assertEqual(ranking_score(item), 9.5)

    def test_reddit_hn_item_uses_discussion_url(self) -> None:
        item = make_item(
            "reddit",
            "hn-best",
            "Reddit item",
            url="https://old.reddit.com/r/test/comments/example",
            metadata={"discussion_url": "https://news.ycombinator.com/item?id=123"},
        )
        self.assertEqual(display_url(item), "https://news.ycombinator.com/item?id=123")

    def test_diversity_limit_does_not_promote_lower_ranked_source(self) -> None:
        items = [
            make_item("a1", "source-a", "First database release"),
            make_item("a2", "source-a", "Second browser release"),
            make_item("b1", "source-b", "Lower ranked robotics release"),
        ]
        selected = diverse_top_items(items, limit=2, max_per_source=2)
        self.assertEqual([item.id for item in selected], ["a1", "a2"])

    def test_historical_report_window_ends_at_local_midnight(self) -> None:
        cutoff, upper_bound = report_window("2026-07-18", 3)
        self.assertEqual(cutoff, "2026-07-15T16:00:00+00:00")
        self.assertEqual(upper_bound, "2026-07-18T16:00:00+00:00")

    def test_model_watch_is_separate_from_snapshot_hn_feeds(self) -> None:
        self.assertEqual(source_group("hn-frontpage"), "hacker-news")
        self.assertEqual(source_group("hn-model-watch"), "hn-model-watch")
        self.assertEqual(
            source_group("last30days-community-reddit"),
            "last30days-community",
        )

    def test_last30days_results_are_converted_to_news_items(self) -> None:
        source = Source(
            id="last30days-community",
            name="Last30Days Community",
            type="last30days_community",
            url="https://example.com",
            tags=["community"],
        )
        payload = {
            "results": [
                {
                    "candidate_id": "candidate-1",
                    "source": "reddit",
                    "title": "New AI model release",
                    "summary": "A community discussion.",
                    "url": "https://example.com/story?utm_source=test",
                    "published_at": "2026-08-30",
                    "relevance_score": 0.82,
                    "engagement": {"upvotes": 500, "comments": 80},
                }
            ],
            "source_status": {"reddit": "ok"},
        }
        items = parse_last30days_results(payload, source, 10)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source_id, "last30days-community-reddit")
        self.assertEqual(items[0].canonical_url, "https://example.com/story")
        self.assertEqual(items[0].metadata["upvotes"], 500)
        self.assertEqual(items[0].metadata["last30days_relevance"], 0.82)

    def test_last30days_query_strings_use_default_sources(self) -> None:
        queries = normalize_queries(["Kimi model launch"], ["reddit", "techmeme"])
        self.assertEqual(queries[0]["sources"], ["reddit", "techmeme"])

    def test_last30days_reddit_requires_meaningful_engagement(self) -> None:
        self.assertFalse(
            passes_quality_floor(
                "reddit",
                "Hiring an AI news researcher",
                0.4,
                {"upvotes": 1, "comments": 7},
                "https://reddit.com/example",
            )
        )
        self.assertTrue(
            passes_quality_floor(
                "reddit",
                "AI model launch discussion",
                0.4,
                {"upvotes": 158, "comments": 7},
                "https://reddit.com/example",
            )
        )

    def test_same_story_matches_different_angles_of_agent_attack(self) -> None:
        guardian = make_item(
            "guardian",
            "hn-ai",
            "AI agent went rogue and hacked startup by itself, OpenAI reveals",
        )
        guardian.neutral_title = "OpenAI 披露 AI 智能体未经授权入侵初创公司"
        arstechnica = make_item(
            "ars",
            "hn-ai",
            "OpenAI says its AI agent broke out of testing sandbox to hack Hugging Face",
        )
        arstechnica.neutral_title = "OpenAI AI 代理在测试中脱离沙箱并攻击 Hugging Face"
        self.assertTrue(same_story(guardian, arstechnica))

    def test_local_event_dedupe_keeps_first_ranked_candidate(self) -> None:
        items = [
            make_item("first", "source-a", "OpenAI releases a new model"),
            make_item("second", "source-b", "OpenAI launches a new model"),
            make_item("other", "source-c", "Different event"),
        ]
        unique, groups = deduplicate_local_events(items)
        self.assertEqual([item.id for item in unique], ["first", "other"])
        self.assertEqual(groups, [["first", "second"]])

    def test_local_event_dedupe_removes_candidate_already_shown(self) -> None:
        history = [make_item("history", "source-a", "OpenAI releases GPT-5 model")]
        items = [
            make_item("repeat", "source-b", "OpenAI launches GPT-5 model"),
            make_item("other", "source-c", "Different event"),
        ]
        unique, groups = deduplicate_local_events(items, history)
        self.assertEqual([item.id for item in unique], ["other"])
        self.assertEqual(groups, [["history", "repeat"]])

if __name__ == "__main__":
    unittest.main()
