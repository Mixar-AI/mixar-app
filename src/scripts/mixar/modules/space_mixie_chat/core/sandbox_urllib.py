# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The ``urllib`` a sandboxed script gets: GET from the asset hosts, no more.

It is the network egress a script is meant to have, so the host allowlist is a
security boundary -- keep it to asset CDNs (S3 / R2). ``_open_asset`` is the one
function that opens a connection, and it checks the address itself. Nothing a
script can read, replace or make fail here leads to an unchecked opener:
``RestrictedUrllib`` has no attributes to assign, and scripts may not import
this module (``sandbox_modules._OWN_MODULES``).
"""

import urllib.request
from urllib.parse import urlparse


def _allowed_asset_hosts():
    """Hosts a sandboxed script may GET from (asset CDNs only). Env-overridable."""
    import os
    raw = os.environ.get("MIXAR_ASSET_HOSTS", "amazonaws.com,cloudflarestorage.com")
    return tuple(h.strip().lower() for h in raw.split(",") if h.strip())


def _asset_url(url) -> str:
    """``url`` as plain text, or PermissionError. The scheme and host gate."""
    # Read once, into an exact str: a script's own object could answer the
    # check with one address and the request with another.
    url = str.__str__(str(url))
    parsed = urlparse(url)
    # Restrict the TRANSPORT first: urllib's default opener includes FileHandler, so
    # a file:// URL whose hostname satisfies the allowlist (file://amazonaws.com/etc/
    # passwd) would otherwise read local files. Only http/https are network egress.
    if parsed.scheme not in ("http", "https"):
        raise PermissionError(
            f"urllib.urlopen: scheme '{parsed.scheme}' is not allowed (http/https only)"
        )
    host = (parsed.hostname or "").lower()
    allowed = _allowed_asset_hosts()
    if not any(host == h or host.endswith("." + h) for h in allowed):
        raise PermissionError(
            f"urllib.urlopen: host '{host}' is not allowed (asset hosts only: "
            f"{', '.join(allowed)})"
        )
    return url


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """An asset host may send us to another asset host, not anywhere else."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, _asset_url(newurl))


def _open_asset(url, timeout=120):
    """GET ``url`` from an asset host. Every road from a script to the network."""
    url = _asset_url(url)
    # Built per call: ProxyHandler reads the proxy settings when it is made.
    opener = urllib.request.build_opener(_CheckedRedirects)
    try:
        return _UrlResponse(opener.open(url, timeout=timeout))
    except PermissionError as exc:
        kind, failed = PermissionError, str(exc)
    except Exception as exc:
        kind, failed = OSError, str(exc) or type(exc).__name__
    # A new error, outside the handler, so it has no context: an HTTPError IS the
    # raw response, and ``error.fp`` leads to its socket and the socket class.
    raise kind(failed)


def _close_quietly(resp):
    try:
        resp.close()
    except Exception:
        pass


class _UrlResponse:
    """read()-only wrapper over an HTTP response.

    The raw response is captured in closures — NO instance attribute references it (so
    ``response._resp`` etc. don't exist), and ``read`` is a plain function (no
    ``__self__``/``__func__``). Combined with the AST validator blocking
    ``__closure__``/``__self__``/``__func__``, a sandboxed script cannot reach the
    underlying response (its ``status`` / ``fp`` / socket). ``close`` and a ``headers``
    with the length alone are there for ``asset_cache.download``. Any other attribute
    falls through to ``__getattr__`` and is denied.
    """

    def __init__(self, resp):
        length = getattr(resp, "headers", {}).get("Content-Length")
        self.headers = {} if length is None else {"Content-Length": str(length)}
        self.read = lambda *a, **k: resp.read(*a, **k)
        self.close = lambda: _close_quietly(resp)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def __getattr__(self, name):
        raise PermissionError("urllib response: only read() is available in the sandbox")


class RestrictedUrllib:
    """Restricted urllib: ONLY GETs from allowlisted asset hosts."""

    __slots__ = ()  # nothing to assign: no opener, no host list

    # For script_prefetch.py, which warms the cache on a worker thread. A script
    # can call them too, so they are the checked functions themselves.
    _check_url = staticmethod(_asset_url)
    _urlopen = staticmethod(_open_asset)

    def urlopen(self, url, timeout=120):
        return _open_asset(url, timeout)

    def prefetch(self, urls, timeout=120):
        """Concurrently GET a batch of allowlisted URLs into temp files.

        Returns {url: local_path or None}. Bulk companion to urlopen: agent
        scripts run on Blender's main thread, and downloading a texture/asset
        set one-by-one froze the app past the backend tool timeout (the
        terrain Patina apply pulls ~12 maps). The same scheme/host gate
        applies per URL; a disallowed or failed URL maps to None instead of
        raising, so one bad entry never voids the batch. Worker threads and
        the real open() live HERE, outside the sandbox namespace — the script
        only ever receives file paths in the temp directory.
        """
        import concurrent.futures as _futures
        from mixar.modules.common.agent_execution import asset_cache

        out = {}
        allowed = []
        seen = set()
        for url in list(urls or [])[:32]:
            u = str.__str__(str(url))
            if u in seen:
                continue
            seen.add(u)
            try:
                allowed.append(_asset_url(u))
            except Exception:
                out[u] = None

        def _fetch(u):
            try:
                return u, asset_cache.download(u, opener=_open_asset, timeout=timeout)
            except Exception:
                return u, None

        if allowed:
            workers = min(6, len(allowed))
            with _futures.ThreadPoolExecutor(max_workers=workers) as pool:
                for u, path in pool.map(_fetch, allowed):
                    out[u] = path
        return out

    def cached_file(self, url):
        """Nonblocking cache lookup for a prepared first-party asset script."""
        from mixar.modules.common.agent_execution import asset_cache

        return asset_cache.cached_path(_asset_url(url))

    def __getattr__(self, name):
        raise AttributeError(
            f"urllib.{name} is not available in the sandbox. "
            "Allowed: urlopen(url) GET, prefetch(urls), cached_file(url) to asset hosts only",
            name=name,
        )


RESTRICTED_URLLIB = RestrictedUrllib()
