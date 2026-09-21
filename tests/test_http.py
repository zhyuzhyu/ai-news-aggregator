from __future__ import annotations

import unittest
from unittest.mock import MagicMock, Mock, call, patch

import httpx

from ai_news.http import RequestPolicy, resolve_request_policy, with_proxy_fallback
from ai_news.models import Source


def client_context(client: object) -> MagicMock:
    context = MagicMock()
    context.__enter__.return_value = client
    return context


class HttpTest(unittest.TestCase):
    def test_source_request_policy_overrides_common_fields(self) -> None:
        defaults = {
            "request_policy": {
                "timeout_seconds": 12,
                "request_interval_seconds": 0,
                "fallback_delay_seconds": 0,
                "retry_429_seconds": None,
            }
        }
        source = Source(
            id="arxiv",
            name="arXiv",
            type="rss",
            url="https://rss.arxiv.org/rss/cs.AI",
            config={
                "request_policy": {
                    "timeout_seconds": 45,
                    "request_interval_seconds": 3,
                    "retry_429_seconds": 10,
                }
            },
        )

        policy = resolve_request_policy(defaults, source)

        self.assertEqual(
            policy,
            RequestPolicy(
                timeout_seconds=45,
                request_interval_seconds=3,
                fallback_delay_seconds=0,
                retry_429_seconds=10,
            ),
        )

    @patch("ai_news.http.time.sleep")
    @patch("ai_news.http.create_client")
    def test_proxy_fallback_waits_before_direct(self, create_client, sleep) -> None:
        create_client.side_effect = [client_context(object()), client_context(object())]
        action = Mock(side_effect=[httpx.ReadTimeout("timed out"), "ok"])

        result = with_proxy_fallback(
            45,
            action,
            fallback_delay_seconds=3,
        )

        self.assertEqual(result, "ok")
        sleep.assert_called_once_with(3)
        self.assertEqual(
            create_client.call_args_list,
            [call(timeout=45, use_proxy=True), call(timeout=45, use_proxy=False)],
        )

    @patch("ai_news.http.time.sleep")
    @patch("ai_news.http.create_client")
    def test_rate_limit_retries_once_after_ten_seconds(self, create_client, sleep) -> None:
        request = httpx.Request("GET", "https://example.com/feed")
        response = httpx.Response(429, request=request)
        rate_limit_error = httpx.HTTPStatusError(
            "rate limited",
            request=request,
            response=response,
        )
        create_client.side_effect = [client_context(object()), client_context(object())]
        action = Mock(side_effect=[rate_limit_error, "ok"])

        result = with_proxy_fallback(
            45,
            action,
            retry_429_seconds=10,
        )

        self.assertEqual(result, "ok")
        sleep.assert_called_once_with(10)
        self.assertEqual(
            create_client.call_args_list,
            [call(timeout=45, use_proxy=True), call(timeout=45, use_proxy=True)],
        )

    @patch("ai_news.http.time.sleep")
    @patch("ai_news.http.create_client")
    def test_rate_limit_does_not_retry_twice(self, create_client, sleep) -> None:
        request = httpx.Request("GET", "https://example.com/feed")
        response = httpx.Response(429, request=request)
        rate_limit_error = httpx.HTTPStatusError(
            "rate limited",
            request=request,
            response=response,
        )
        create_client.side_effect = [client_context(object()), client_context(object())]
        action = Mock(side_effect=[rate_limit_error, rate_limit_error])

        with self.assertRaises(httpx.HTTPStatusError):
            with_proxy_fallback(
                45,
                action,
                retry_429_seconds=10,
            )

        sleep.assert_called_once_with(10)


if __name__ == "__main__":
    unittest.main()
