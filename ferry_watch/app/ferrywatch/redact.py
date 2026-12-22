"""Keeps keys, tokens and passwords out of what the app shows or logs. A failed request's error
has the whole address in it, and with the Land Survey's services the address has ben's key."""

from __future__ import annotations

import logging
import re
from typing import Iterable

_SECRET = re.compile(r"(?i)((?:api[-_]?key|token|key|password|authorization)\s*[=:]\s*)([^&\s\"']+)")


def redact(text: str, secrets: Iterable[str | None] = ()) -> str:
    for secret in secrets:
        if secret and len(secret) >= 4:
            text = text.replace(secret, "***")
    return _SECRET.sub(r"\1***", text)


def reason(err: BaseException) -> str:
    """What went wrong, for the panel."""
    return redact(str(err)) or type(err).__name__


class Formatter(logging.Formatter):
    """For every line of the log, whoever writes it."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))
