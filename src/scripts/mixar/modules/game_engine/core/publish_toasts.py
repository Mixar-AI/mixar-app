# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""What the user sees of a publish: one toast that changes with it (main thread).

Titles are shown whole: the toast wraps, the dialog widens, and the publish
itself keeps to ``TITLE_LIMIT``, so the user approves exactly what goes online."""

from __future__ import annotations

from mixar.modules.common.i18n import n_, rpt_
from mixar.modules.common.notifications.store import NotificationAction, get_notification_store
from mixar.modules.web_publish.core.publish_state import format_message

from .publish_state import READY, Publish

TOAST_ID = "mixar_game_publish"
APPROVE = "mixar.game_publish_approve"
CANCEL = "mixar.game_publish_cancel"


def consequence(publish: Publish) -> str:
    """What saying yes does, translated: in the toast and again in the dialog."""
    if publish.share_id:
        return rpt_("It replaces the version that is online now. The link stays the same.")
    return rpt_("It goes online. Anyone with the link can play it.")


def question(publish: Publish, changed: bool) -> str:
    """The dialog's text: the consequence, and which version it is about."""
    if not changed:
        return consequence(publish)
    return consequence(publish) + "\n" + rpt_(
        "The game changed since this was asked. The version you have now will be published.")


def _push(kind: str, title: str, body: str, **options) -> None:
    get_notification_store().push(kind, title, body, priority="high", id=TOAST_ID, **options)


def ask(publish: Publish) -> None:
    _push("info", rpt_("Publish “{title}” to the web?").format(title=publish.title), consequence(publish),
          ttl_ms=0, dismissible=False,
          actions=[NotificationAction(label=n_("Publish"), operator=APPROVE, style="primary"),
                   NotificationAction(label=n_("Cancel"), operator=CANCEL)])


def uploading(publish: Publish) -> None:
    _push("info", rpt_("Publishing “{title}”…").format(title=publish.title),
          n_("You can keep working."), ttl_ms=0,
          actions=[NotificationAction(label=n_("Cancel"), operator=CANCEL)])


def outcome(publish: Publish) -> None:
    if publish.status == READY:
        actions = [NotificationAction(label=n_("Open"), url=publish.url, style="primary")] if publish.url else []
        _push("success", rpt_("“{title}” is online").format(title=publish.title),
              n_("Anyone with the link can play it."), actions=actions)
        return
    template, args = publish.toast
    if template:
        _push("error", n_("Your game was not published"), format_message(rpt_(template), args))
    else:  # the user cancelled: they know
        dismiss()


def offline() -> None:
    _push("info", n_("Your game is offline"), n_("Its link no longer works."))


def dismiss() -> None:
    get_notification_store().dismiss(TOAST_ID)
