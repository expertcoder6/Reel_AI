from __future__ import annotations

import ipaddress
import socket
import threading
import time
from collections import defaultdict, deque
from urllib.parse import urlparse

from app.core.exceptions import AppError


def assert_public_https_url(url: str, resolve=socket.getaddrinfo) -> None:
    """Reject provider result URLs that could reach internal services."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise AppError("DOWNLOAD_FAILED", "Result URL is not a valid HTTPS URL.", retryable=False)
    try:
        infos = resolve(parsed.hostname, parsed.port or 443)
    except OSError as exc:
        raise AppError("DOWNLOAD_FAILED", "Result host could not be resolved.") from exc
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise AppError("DOWNLOAD_FAILED", "Result URL points to a private address.", retryable=False)


class SlidingWindowLimiter:
    """In-process limiter. Sufficient for a single API container."""

    def __init__(self, limit: int, window_seconds: float = 60, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window_seconds, clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        now = self.clock()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] >= self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                raise AppError("RATE_LIMITED_LOCAL")
            hits.append(now)
