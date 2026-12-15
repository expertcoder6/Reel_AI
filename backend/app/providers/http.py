"""Shared HTTPX wrapper: timeouts, error classification, bounded safe retries, downloads."""
from __future__ import annotations

import contextvars
import random
import re
import time
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin

import httpx

from app.core.exceptions import AppError
from app.core.security import assert_public_https_url

MAX_RETRIES = 5
MAX_RETRY_AFTER_SECONDS = 120
_retry_observer: contextvars.ContextVar[Callable[[dict], None] | None] = contextvars.ContextVar(
    "provider_retry_observer", default=None)


@contextmanager
def observe_retries(observer: Callable[[dict], None]):
    token = _retry_observer.set(observer)
    try:
        yield
    finally:
        _retry_observer.reset(token)


def _safe_provider_message(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    error = body.get("error") if isinstance(body, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    if not isinstance(message, str) or not message.strip():
        return None
    message = re.sub(r"AIza[0-9A-Za-z_-]{20,}", "[redacted]", message)
    message = re.sub(r"(?i)\bBearer\s+\S+", "Bearer [redacted]", message)
    message = re.sub(r"(?i)(api[_ -]?key|token)\s*[:=]\s*['\"]?[^,\s'\"]+", r"\1=[redacted]", message)
    return message[:500]


def _retry_after_seconds(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=UTC)
        return max(0.0, (retry_at - datetime.now(UTC)).total_seconds())


def classify(response: httpx.Response, provider: str) -> AppError:
    status = response.status_code
    # The body is inspected for keywords only; it is never logged or returned.
    body = response.text[:4000].lower()
    provider_message = _safe_provider_message(response)
    details = {"provider": provider, "http_status": status}
    if provider_message:
        details["provider_message"] = provider_message
    message = f"{provider} returned HTTP {status}: {provider_message}" if provider_message else None
    if status == 402 or "insufficient_credit" in body or "insufficient credit" in body:
        return AppError("INSUFFICIENT_CREDITS", message, details=details, safe_to_resubmit=False)
    if "quota_exceeded" in body or "quotaexceeded" in body or "quota exhausted" in body or "per day" in body:
        return AppError("QUOTA_EXHAUSTED", message, details=details)
    if status in (401, 403):
        return AppError("INVALID_API_KEY", message, details=details)
    if status == 429:
        return AppError("RATE_LIMITED", message, details=details, safe_to_resubmit=True)
    if status >= 500:
        return AppError("PROVIDER_UNAVAILABLE", message, retryable=status in (500, 502, 503, 504),
                        details=details)
    return AppError("PROVIDER_REQUEST_REJECTED", message, details=details)


class ProviderHTTP:
    def __init__(self, provider: str, base_url: str, headers: dict[str, str], timeout: float,
                 max_retries: int = 2, transport: httpx.BaseTransport | None = None, sleep=time.sleep,
                 random_source=random.random):
        self.provider = provider
        self.max_retries = min(max(0, max_retries), MAX_RETRIES)
        self.sleep, self.random_source = sleep, random_source
        self.client = httpx.Client(base_url=base_url.rstrip("/"), headers=headers,
                                   timeout=timeout, transport=transport)

    def request(self, method: str, url: str, *, idempotent: bool | None = None,
                retry_limit: int | None = None, **kwargs) -> httpx.Response:
        """Retry idempotent calls on transient errors; others only if surely not accepted."""
        idempotent = method == "GET" if idempotent is None else idempotent
        retry_limit = self.max_retries if retry_limit is None else min(max(0, retry_limit), MAX_RETRIES)
        attempt = 0
        while True:
            try:
                response = self.client.request(method, url, **kwargs)
                if response.is_success:
                    return response
                error = classify(response, self.provider)
                retry_after = _retry_after_seconds(response.headers.get("Retry-After"))
                if retry_after is not None:
                    error.details["retry_after_seconds"] = retry_after
            except httpx.ConnectError:
                error = AppError("PROVIDER_UNAVAILABLE", safe_to_resubmit=True)
                retry_after = None
            except httpx.TimeoutException:
                error = AppError("PROVIDER_TIMEOUT")
                retry_after = None
            except httpx.HTTPError:
                error = AppError("PROVIDER_UNAVAILABLE")
                retry_after = None
            http_status = error.details.get("http_status")
            transient_status = http_status in (500, 502, 503, 504) or error.code == "RATE_LIMITED"
            transient_network_error = http_status is None and error.code in (
                "PROVIDER_UNAVAILABLE", "PROVIDER_TIMEOUT")
            transient = error.retryable and (transient_status or transient_network_error)
            if not (transient and (idempotent or error.safe_to_resubmit)) or attempt >= retry_limit:
                error.details.update(retry_attempts=attempt, retry_limit=retry_limit,
                                     retry_status="exhausted" if attempt else "not_retried")
                raise error
            if retry_after is not None and retry_after > MAX_RETRY_AFTER_SECONDS:
                error.details.update(retry_attempts=attempt, retry_limit=retry_limit,
                                     retry_status="not_retried_retry_after_too_long")
                raise error
            attempt += 1
            backoff = min(2 ** (attempt - 1), 20)
            delay = max(self.random_source() * backoff, retry_after or 0)
            retry_event = {
                "provider": self.provider,
                "attempt": attempt,
                "retry_limit": retry_limit,
                "error_code": error.code,
                "http_status": http_status,
                "provider_message": error.details.get("provider_message"),
                "delay_seconds": round(delay, 3),
            }
            observer = _retry_observer.get()
            if observer:
                observer(retry_event)
            self.sleep(delay)

    def json(self, method: str, url: str, **kwargs) -> dict:
        response = self.request(method, url, **kwargs)
        try:
            data = response.json()
        except ValueError as exc:
            raise AppError("PROVIDER_BAD_RESPONSE") from exc
        if not isinstance(data, dict):
            raise AppError("PROVIDER_BAD_RESPONSE")
        return data


def require(data: dict, *path):
    """Fetch a nested field or fail loudly; never invent a value."""
    current = data
    for key in path:
        try:
            current = current[key]
        except (KeyError, IndexError, TypeError) as exc:
            raise AppError("PROVIDER_BAD_RESPONSE", f"Missing field: {'.'.join(map(str, path))}") from exc
    if current in (None, ""):
        raise AppError("PROVIDER_BAD_RESPONSE", f"Empty field: {'.'.join(map(str, path))}")
    return current


def download(url: str, out: Path, max_bytes: int, timeout: float = 300,
             transport: httpx.BaseTransport | None = None, check_url=assert_public_https_url) -> None:
    """Stream a result URL to disk, validating every redirect hop."""
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with httpx.Client(timeout=timeout, transport=transport) as client:
            for _ in range(5):
                check_url(url)
                with client.stream("GET", url) as response:
                    if response.is_redirect:
                        url = urljoin(url, response.headers["location"])
                        continue
                    if not response.is_success:
                        status = response.status_code
                        raise AppError("DOWNLOAD_FAILED", details={"http_status": status},
                                       retryable=status == 429 or status >= 500)
                    size = 0
                    with out.open("wb") as handle:
                        for chunk in response.iter_bytes():
                            size += len(chunk)
                            if size > max_bytes:
                                raise AppError("DOWNLOAD_FAILED", "The file is too large.", retryable=False)
                            handle.write(chunk)
                    return
            raise AppError("DOWNLOAD_FAILED", "Too many redirects.")
    except httpx.HTTPError as exc:
        raise AppError("DOWNLOAD_FAILED") from exc
