# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Client for ``/api/v1/game-shares``, the host of published games.

Built like ``web_publish.core.publish_api`` and sharing its storage PUT: the
backend calls go through ``HTTPClient`` with its own retries off (a create
makes a row), the presigned PUTs through plain ``requests`` with no bearer
token. Every failure is a ``PublishApiError`` whose ``code`` is the host's own,
or one of ours where the host gave none:

- ``publishing_unavailable``: the routes answer 404, this server has no host
- ``login_required``: signed out, or a guest
- ``rate_limited``, ``server_error``, ``network``, ``upload_failed``, ``malformed``

Runs on the publish thread; construct the service on the main thread.
"""

from __future__ import annotations

import os
from urllib.parse import quote, urlparse

import requests

from mixar.config.logging_config import get_logger
from mixar.modules.common.api.client import HTTPClient
from mixar.modules.common.api.constants import APIModule
from mixar.modules.common.api.exceptions import (
    AuthenticationError,
    ConnectionError as ApiConnectionError,
    HTTPClientError,
    LoginRequiredError,
    TimeoutError as ApiTimeoutError,
)
from mixar.modules.common.api.services.base_service import BaseService
from mixar.modules.common.i18n import n_
from mixar.modules.web_publish.core.links import safe_share_link
from mixar.modules.web_publish.core.publish_api import (
    PublishApiError,
    UploadCancelled,
    _network_error,
    _ProgressReader,
    _put,
    valid_scene_id,
)

__all__ = ["GameShareService", "PublishApiError", "UploadCancelled", "put_file", "safe_play_link",
           "valid_share_id"]

_logger = get_logger(__name__)
API_TIMEOUT_SECONDS = 30
CREATE_TIMEOUT_SECONDS = 60  # the title is moderated first
# The host checks and copies every uploaded file before it answers.
PUBLISH_TIMEOUT_SECONDS = 180

valid_share_id = valid_scene_id  # a UUID or "": the id comes back from the .blend


def safe_play_link(url) -> str:
    """The game's link, or "" when it is not a plain https address.

    Only for a link this session got from the API over its own signed-in
    connection. The play host is a different host than the API on purpose (a
    game's code must not run on ours), so it cannot be checked against the
    API's; a link read back from a file must be, with ``safe_share_link``."""
    try:
        host = urlparse(str(url or "")).hostname or ""
    except ValueError:
        return ""
    return safe_share_link(url, hosts=[host.lower().rstrip(".")]) if host else ""


def _refusal(exc: HTTPClientError) -> tuple:
    """``(code, message)`` as the host sent them, or "" for what it left out.

    The code sits in ``data.code`` (``data.reason`` for a moderation refusal);
    a body without the standard envelope has it beside ``message``, or nested
    in it."""
    body = getattr(exc, "response_data", None)
    if isinstance(body, dict) and isinstance(body.get("detail"), dict):
        body = body["detail"]
    if not isinstance(body, dict):
        return "", ""
    message, data = body.get("message"), body.get("data")
    nested = message if isinstance(message, dict) else {}
    for holder in (data if isinstance(data, dict) else {}, body, nested):
        code = next((holder[k] for k in ("code", "reason") if isinstance(holder.get(k), str) and holder[k]), "")
        if code:
            break
    text = nested.get("message") if nested else message
    return code, text if isinstance(text, str) else ""


def _http_error(exc: HTTPClientError) -> PublishApiError:
    status = int(getattr(exc, "status_code", 0) or 0)
    code, message = _refusal(exc)
    if isinstance(exc, (AuthenticationError, LoginRequiredError)) or code == "login_required":
        return PublishApiError(n_("Sign in to Mixar to publish a game."), code="login_required", status_code=status)
    if status == 404 and not code:
        return PublishApiError(n_("Publishing games is not available on this Mixar server yet."),
                               code="publishing_unavailable", status_code=status)
    if status == 404:
        return PublishApiError(n_("The game published from this scene is no longer there, or belongs to another account."),
                               code=code, status_code=status)
    if status == 429 and not code:
        return PublishApiError(n_("Too many publishes in a short time. Try again later."),
                               code="rate_limited", status_code=status)
    if message and code:
        return PublishApiError("{message}", code=code, status_code=status, params={"message": message})
    return PublishApiError(n_("The game host could not do that (HTTP {status})."), code=code or "server_error",
                           status_code=status, params={"status": status})


def _malformed() -> PublishApiError:
    return PublishApiError(n_("The game host gave an answer Mixar does not understand."), code="malformed")


class GameShareService(BaseService):
    def __init__(self, client: HTTPClient | None = None):
        super().__init__(client or HTTPClient(timeout=API_TIMEOUT_SECONDS, retry_count=0))

    @property
    def module(self) -> APIModule:
        return APIModule.GAME_SHARES

    def _call(self, method: str, *segments: str, **kwargs) -> dict:
        path = "/".join(quote(segment, safe="") for segment in segments)
        try:
            response = getattr(self, method)(path, **kwargs)
        except (ApiConnectionError, ApiTimeoutError, requests.exceptions.RequestException) as exc:
            raise _network_error(exc, self._endpoint(path), "game_publish " + method) from exc
        except HTTPClientError as exc:
            raise _http_error(exc) from exc
        payload = getattr(response, "data", None)
        if not isinstance(payload, dict) or payload.get("status") != "success":
            raise _malformed()
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _id(share_id) -> str:
        share_id = valid_share_id(share_id)
        if not share_id:
            raise PublishApiError(n_("This scene has not been published yet."), code="not_published")
        return share_id

    def create(self, title: str, files: list, share_id: str = "") -> dict:
        """Declare a build: ``{share_id, revision, url, uploads: {name: (url, headers)}}``.
        With ``share_id`` it will replace what that game's link serves; ``url``
        is then the link already online."""
        body = {"title": title, "files": [{"name": name, "bytes": size} for name, size in files]}
        if share_id:
            body["share_id"] = self._id(share_id)
        data = self._call("post", "", json=body, timeout=CREATE_TIMEOUT_SECONDS)
        try:
            uploads = {str(item["name"]): (str(item["url"]), dict(item.get("headers") or {}))
                       for item in data["uploads"]}
            created = {"share_id": valid_share_id(data["share"]["id"]), "revision": str(data["revision"]),
                       "url": safe_play_link(data["share"].get("url")), "uploads": uploads}
        except (KeyError, TypeError, ValueError, AttributeError):
            raise _malformed() from None
        if not created["share_id"] or set(uploads) != {name for name, _size in files}:
            raise _malformed()
        return created

    def publish(self, share_id: str, revision: str) -> dict:
        """Put the uploaded files online; ``{share_id, slug, url}``. Asking
        again for the same revision is safe and answers the same."""
        share = self._call("post", self._id(share_id), "publish", json={"revision": revision},
                           timeout=PUBLISH_TIMEOUT_SECONDS)
        url = safe_play_link(share.get("url"))
        if not url:
            _logger.warning("the game host answered without a usable https link")
        return {"share_id": self._id(share_id), "slug": str(share.get("slug") or ""), "url": url}

    def discard(self, share_id: str, revision: str) -> None:
        """Drop one upload that will not be published. Never touches a live game."""
        self._call("delete", self._id(share_id), "upload", revision)

    def remove(self, share_id: str) -> None:
        """Take the game offline."""
        self._call("delete", self._id(share_id))


def put_file(url: str, headers: dict, path: str, size: int, on_progress=None, should_cancel=None) -> None:
    """One presigned PUT with the headers it was signed for."""
    try:
        if os.path.getsize(path) != size:
            raise FileNotFoundError
        handle = open(path, "rb")
    except OSError:
        raise PublishApiError(n_("The built game is no longer on this computer. Build it again."),
                              code="build_missing") from None
    with handle:
        response = _put(url, _ProgressReader(handle, size, on_progress, should_cancel),
                        {**headers, "Content-Length": str(size)})
    if response.status_code >= 300:
        raise PublishApiError(n_("A file could not be uploaded (HTTP {status})."), code="upload_failed",
                              status_code=response.status_code, params={"status": response.status_code})
