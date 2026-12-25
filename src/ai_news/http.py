from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from .config import proxy_url
from .models import Source


@dataclass(frozen=True, slots=True)
class RequestPolicy:
    timeout_seconds: float = 25
    request_interval_seconds: float = 0
    fallback_delay_seconds: float = 0
    retry_429_seconds: float | None = None


def resolve_request_policy(defaults: dict, source: Source) -> RequestPolicy:
    default_policy = defaults.get("request_policy")
    source_policy = source.config.get("request_policy")
    common = default_policy if isinstance(default_policy, dict) else {}
    overrides = source_policy if isinstance(source_policy, dict) else {}
    values = {**common, **overrides}
    retry_429_seconds = values.get("retry_429_seconds")
    return RequestPolicy(
        timeout_seconds=float(values.get("timeout_seconds") or 25),
        request_interval_seconds=float(values.get("request_interval_seconds") or 0),
        fallback_delay_seconds=float(values.get("fallback_delay_seconds") or 0),
        retry_429_seconds=(
            None if retry_429_seconds is None else float(retry_429_seconds)
        ),
    )


def create_client(timeout: float = 25.0, use_proxy: bool = True) -> httpx.Client:
    headers = {
        "User-Agent": "ai-news-aggregator/0.1 (+local)",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    proxy = proxy_url() if use_proxy else None
    return httpx.Client(
        headers=headers,
        timeout=timeout,
        follow_redirects=True,
        proxy=proxy,
        trust_env=use_proxy,
    )


def with_proxy_fallback(
    timeout: float,
    action: Callable[[httpx.Client], object],
    *,
    fallback_delay_seconds: float = 0,
    retry_429_seconds: float | None = None,
) -> object:
    last_error: Exception | None = None
    retried_429 = False
    for use_proxy in (True, False):
        mode = "proxy" if use_proxy else "direct"
        while True:
            try:
                with create_client(timeout=timeout, use_proxy=use_proxy) as client:
                    return action(client)
            except httpx.HTTPStatusError as exc:
                if (
                    exc.response.status_code == 429
                    and retry_429_seconds is not None
                    and not retried_429
                ):
                    retried_429 = True
                    print(
                        f"http {mode} rate limited; retry in {retry_429_seconds:g}s",
                        flush=True,
                    )
                    time.sleep(retry_429_seconds)
                    continue
                raise
            except (
                httpx.ConnectError,
                httpx.ConnectTimeout,
                httpx.ProxyError,
                httpx.ReadError,
                httpx.ReadTimeout,
                httpx.RemoteProtocolError,
            ) as exc:
                if is_tls_certificate_error(exc):
                    raise
                log_fallback(mode, exc, will_retry=use_proxy)
                last_error = exc
                if use_proxy and fallback_delay_seconds > 0:
                    print(
                        f"http proxy fallback delayed {fallback_delay_seconds:g}s",
                        flush=True,
                    )
                    time.sleep(fallback_delay_seconds)
                break
    if last_error:
        raise last_error
    raise RuntimeError("HTTP request failed without an exception")


def with_request_policy(
    policy: RequestPolicy,
    action: Callable[[httpx.Client], object],
) -> object:
    return with_proxy_fallback(
        policy.timeout_seconds,
        action,
        fallback_delay_seconds=policy.fallback_delay_seconds,
        retry_429_seconds=policy.retry_429_seconds,
    )


def log_fallback(mode: str, exc: Exception, will_retry: bool) -> None:
    message = f"{type(exc).__name__}: {exc}"
    action = "retry direct" if will_retry else "no more fallback"
    print(f"http {mode} failed; {action}: {message}", flush=True)


def is_tls_certificate_error(exc: Exception) -> bool:
    current: BaseException | None = exc
    while current:
        if "CERTIFICATE_VERIFY_FAILED" in str(current):
            return True
        current = current.__cause__ or current.__context__
    return False
