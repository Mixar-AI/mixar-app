# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""The publish toast: progress and outcome outside the Export popup.

The popup closes as soon as the pointer leaves it, and a publish can run for
minutes. One toast is updated in place. Dismissing it while the publish runs
hides the progress; the outcome is still announced."""

from mixar.modules.common.i18n import iface_, n_
from mixar.modules.web_publish.core.links import safe_share_link
from mixar.modules.web_publish.core.publish_state import (
    BUSY_STATUSES,
    STATUS_CANCELLED,
    STATUS_DONE,
    STATUS_ERROR,
    STATUS_EXPORTING,
    STATUS_FINALIZING,
    STATUS_UPLOADING,
    format_message,
)

TOAST_ID = "mixar_web_publish"
STATUS_LABELS = {
    STATUS_EXPORTING: n_("Exporting scene…"),
    STATUS_UPLOADING: n_("Uploading…"),
    STATUS_FINALIZING: n_("Finalizing…"),
}
_last = {"publish": "", "content": None}


def _content(progress, result):
    """``(type, title, body, link)`` for this progress, or None for no toast."""
    if progress.status in BUSY_STATUSES:
        title = STATUS_LABELS[progress.status]
        detail = progress.detail if progress.detail != title else ""
        body = format_message(iface_(detail), progress.detail_args) if detail else ""
        if progress.status == STATUS_UPLOADING:
            body = f"{int(progress.progress * 100)}%"
        return "info", title, body, ""
    if progress.status == STATUS_DONE:
        url = result.share_url or result.viewer_url
        return "success", n_("Publish to Web"), result.slug, safe_share_link(url) if url else ""
    if progress.status == STATUS_ERROR:
        return ("error", n_("Publish failed"),
                format_message(iface_(progress.error), progress.error_args), "")
    return None


def update(publish_id, progress, result) -> None:
    """Main thread, from the publish state timer."""
    from mixar.modules.common.notifications.store import NotificationAction, get_notification_store

    store = get_notification_store()
    if _last["publish"] != publish_id:
        _last.update(publish=publish_id, content=None)
    if progress.status == STATUS_CANCELLED:
        store.dismiss(TOAST_ID)
        return
    content = _content(progress, result)
    if content is None or content == _last["content"]:
        return
    busy = progress.status in BUSY_STATUSES
    if busy and _last["content"] is not None and not store.contains(TOAST_ID):
        return  # the user dismissed it
    _last["content"] = content
    kind, title, body, link = content
    actions = []
    if busy:
        actions = [NotificationAction(label=n_("Cancel"), operator="mixar.web_publish_cancel")]
    elif link:
        actions = [NotificationAction(label=n_("Open in Browser"), url=link, style="primary")]
    store.push(type_str=kind, title=title, body=body, actions=actions, ttl_ms=0, id=TOAST_ID)
