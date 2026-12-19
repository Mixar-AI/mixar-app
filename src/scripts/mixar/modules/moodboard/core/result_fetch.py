# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fetch a generation result URL: HTTPS only, size-capped. Worker threads only."""

from urllib.parse import urlsplit
import urllib.request

MAX_RESULT_BYTES = 64 * 1024 * 1024

# No FileHandler/FTPHandler: a result URL can never read a local file.
_OPENER = urllib.request.OpenerDirector()
for _handler in (urllib.request.HTTPSHandler, urllib.request.HTTPRedirectHandler,
                 urllib.request.HTTPErrorProcessor, urllib.request.HTTPDefaultErrorHandler):
    _OPENER.add_handler(_handler())


def fetch(url: str, limit: int = MAX_RESULT_BYTES, timeout: float = 60.0) -> bytes:
    """GET ``url`` (https only) and return at most ``limit`` bytes, else raise."""
    if urlsplit(str(url or "")).scheme.lower() != "https":
        raise ValueError("Result URL must use https")
    with _OPENER.open(url, timeout=timeout) as response:
        if urlsplit(response.geturl()).scheme.lower() != "https":
            raise ValueError("Result URL redirected off https")
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Result is too large")
    return data
