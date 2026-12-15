from __future__ import annotations

import logging
import re

_SECRET = re.compile(
    r"(?i)(authorization|api[-_]?key|xi-api-key|x-goog-api-key|token)([\"']?\s*[:=]\s*[\"']?)(bearer\s+)?[^\s\"',&}]+"
)
_SIGNED_QUERY = re.compile(r"(https?://[^\s?\"']+)\?[^\s\"']+")


def redact(text: str) -> str:
    text = _SECRET.sub(r"\1\2[REDACTED]", text)
    return _SIGNED_QUERY.sub(r"\1?[REDACTED]", text)


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def configure_logging(debug: bool = False) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logging.basicConfig(level=logging.DEBUG if debug else logging.INFO, handlers=[handler], force=True)
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
