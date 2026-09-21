from __future__ import annotations

import unittest
from argparse import Namespace
from unittest.mock import MagicMock, patch

from ai_news.cli import summarize_daily_candidates
from ai_news.db import diverse_top_items, report_window, same_story, source_group
from ai_news.fetchers.last30days import (
    normalize_queries,
    parse_last30days_results,
    passes_quality_floor,
)
from ai_news.llm import (
    EventDedupeResult,
    _request_event_duplicate_groups,
    apply_event_duplicate_groups,
    deduplicate_events,
)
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

        class FakeDatabase:
            def daily_candidates(self, report_date, lookback_days, **kwargs):
                return items

            def prior_report_items(self, report_date):
                return []

        args = Namespace(
            top_n=10,
            max_per_source=3,
            lookback_days=3,
            limit=40,
            min_importance=3.0,
        )
        with (
            patch("ai_news.cli.llm_available", return_value=True),
            patch(
                "ai_news.cli.deduplicate_events",
                return_value=EventDedupeResult(items=items, duplicate_groups=[]),
            ),
        ):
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

    def test_event_groups_keep_highest_ranked_candidate(self) -> None:
        items = [
            make_item("first", "source-a", "First angle"),
            make_item("second", "source-b", "Second angle"),
            make_item("other", "source-c", "Different event"),
        ]
        unique = apply_event_duplicate_groups(items, [], [["C001", "C002"]])
        self.assertEqual([item.id for item in unique], ["first", "other"])

    def test_event_groups_remove_candidate_already_shown(self) -> None:
        history = [make_item("history", "source-a", "Earlier coverage")]
        items = [
            make_item("repeat", "source-b", "Fresh wording"),
            make_item("other", "source-c", "Different event"),
        ]
        unique = apply_event_duplicate_groups(items, history, [["H001", "C001"]])
        self.assertEqual([item.id for item in unique], ["other"])

    def test_event_dedupe_skips_invalid_json_response(self) -> None:
        response = MagicMock()
        response.choices[0].message.content = "not json"
        client = MagicMock()
        client.chat.completions.create.return_value = response

        self.assertEqual(
            _request_event_duplicate_groups(client, "test-model", []),
            [],
        )
        self.assertEqual(client.chat.completions.create.call_count, 2)

    def test_event_dedupe_accepts_json_fenced_response(self) -> None:
        response = MagicMock()
        response.choices[0].message.content = (
            "```json\n"
            '{"duplicate_groups":[{"item_refs":["C001", "C002"]}]}\n'
            "```"
        )
        client = MagicMock()
        client.chat.completions.create.return_value = response

        self.assertEqual(
            _request_event_duplicate_groups(client, "test-model", []),
            [["C001", "C002"]],
        )

    @patch("ai_news.llm._request_event_duplicate_groups")
    @patch("ai_news.llm.create_openai_client")
    def test_event_dedupe_batches_candidates_and_keeps_cross_batch_matches(
        self,
        create_client,
        request_groups,
    ) -> None:
        history = [make_item("history", "source-h", "Earlier coverage")]
        items = [
            make_item("one", "source-a", "First angle"),
            make_item("two", "source-b", "Second angle"),
            make_item("three", "source-c", "Third angle"),
            make_item("repeat", "source-d", "Previously covered"),
            make_item("other", "source-e", "Different event"),
        ]

        def duplicate_groups(_client, _model, entries):
            refs = {str(entry["ref"]) for entry in entries}
            groups = []
            for group in (["C001", "C002"], ["C001", "C003"], ["H001", "C004"]):
                if set(group) <= refs:
                    groups.append(group)
            return groups

        request_groups.side_effect = duplicate_groups
        with patch.dict(
            "os.environ",
            {
                "OPENAI_EVENT_DEDUPE_TIMEOUT_SECONDS": "120",
                "OPENAI_EVENT_DEDUPE_BATCH_SIZE": "2",
            },
        ):
            result = deduplicate_events(items, history)

        create_client.assert_called_once_with(timeout_seconds=120.0)
        self.assertEqual([item.id for item in result.items], ["one", "other"])
        self.assertEqual(
            sorted(result.duplicate_groups),
            [["C001", "C002", "C003"], ["C004", "H001"]],
        )
        self.assertEqual(request_groups.call_count, 6)
        self.assertLessEqual(
            max(len(call.args[2]) for call in request_groups.call_args_list),
            4,
        )


if __name__ == "__main__":
    unittest.main()
