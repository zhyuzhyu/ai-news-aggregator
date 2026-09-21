from __future__ import annotations

import unittest
from unittest.mock import patch

from ai_news.fetchers.rss import fetch_rss
from ai_news.http import RequestPolicy
from ai_news.models import Source


def rss_payload(items: list[tuple[str, str, str]]) -> bytes:
    body = "".join(
        f"<item><title>{title}</title><link>{url}</link><pubDate>{published}</pubDate></item>"
        for title, url, published in items
    )
    return f"<rss version='2.0'><channel>{body}</channel></rss>".encode()


class RssTest(unittest.TestCase):
    @patch("ai_news.fetchers.rss.time.sleep")
    @patch("ai_news.fetchers.rss.with_request_policy")
    def test_multiple_feeds_are_spaced_merged_and_deduplicated(
        self,
        request_with_policy,
        sleep,
    ) -> None:
        request_with_policy.side_effect = [
            rss_payload(
                [
                    (
                        "Older paper",
                        "https://arxiv.org/abs/2607.00001",
                        "Mon, 27 Jul 2026 01:00:00 +0000",
                    ),
                    (
                        "Shared paper",
                        "https://arxiv.org/abs/2607.00002",
                        "Mon, 27 Jul 2026 02:00:00 +0000",
                    ),
                ]
            ),
            rss_payload(
                [
                    (
                        "Shared paper",
                        "https://arxiv.org/abs/2607.00002",
                        "Mon, 27 Jul 2026 02:00:00 +0000",
                    ),
                    (
                        "Newest paper",
                        "https://arxiv.org/abs/2607.00003",
                        "Mon, 27 Jul 2026 03:00:00 +0000",
                    ),
                ]
            ),
        ]
        source = Source(
            id="arxiv-ai-papers",
            name="arXiv AI Papers",
            type="rss",
            url="https://rss.arxiv.org/rss/cs.AI",
            config={
                "urls": [
                    "https://rss.arxiv.org/rss/cs.AI",
                    "https://rss.arxiv.org/rss/cs.LG",
                ],
                "request_policy": {
                    "timeout_seconds": 45,
                    "request_interval_seconds": 3,
                    "fallback_delay_seconds": 3,
                    "retry_429_seconds": 10,
                },
                "per_source_limit": 2,
            },
        )

        items = fetch_rss(
            source,
            {
                "request_policy": {
                    "timeout_seconds": 12,
                    "request_interval_seconds": 0,
                    "fallback_delay_seconds": 0,
                    "retry_429_seconds": None,
                }
            },
        )

        self.assertEqual([item.title for item in items], ["Newest paper", "Shared paper"])
        sleep.assert_called_once_with(3)
        self.assertEqual(request_with_policy.call_count, 2)
        first_call = request_with_policy.call_args_list[0]
        self.assertEqual(
            first_call.args[0],
            RequestPolicy(
                timeout_seconds=45,
                request_interval_seconds=3,
                fallback_delay_seconds=3,
                retry_429_seconds=10,
            ),
        )
        self.assertTrue(callable(first_call.args[1]))
        self.assertEqual(first_call.kwargs, {})


if __name__ == "__main__":
    unittest.main()
