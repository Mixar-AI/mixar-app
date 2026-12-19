# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Update Toasts

Every notification the update system shows, in one place, rendered from
the current :mod:`state` rather than from whatever the caller happened to
know.  One toast id (``UPDATE_NOTIFICATION_ID``) is reused throughout, so
"available", "downloading", "ready to install" and "update failed" are
successive renderings of the same toast instead of a pile-up.
"""

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_, rpt_

from .update_checker import is_forced

logger = get_logger(__name__)


def tag_topbar_redraw():
    """Refresh the topbar update badge (main thread only).

    Usable directly or as a one-shot ``bpy.app.timers`` callback.
    """
    try:
        from ..ui.topbar_badge import tag_topbar_redraw as _badge_redraw

        _badge_redraw()
    except Exception:
        pass
    return None


def _format_size(num_bytes) -> str:
    if num_bytes <= 0:
        return ""
    megabytes = num_bytes / (1024 * 1024)
    if megabytes >= 1024:
        return f"{megabytes / 1024:.1f} GB"
    return f"{megabytes:.0f} MB"


def _download_body(state) -> str:
    """Progress line for a download the user is waiting on."""
    transferred, total = state.download_bytes
    if total > 0 and transferred >= total:
        # Bytes are in; the worker is verifying the signature and the
        # state stays DOWNLOADING until it returns.
        return "Verifying download…"
    percent = int(state.download_progress * 100)
    if total > 0:
        return rpt_("{percent}% — {transferred} of {total}").format(
            percent=percent, transferred=_format_size(transferred), total=_format_size(total))
    if transferred > 0:
        return rpt_("{size} downloaded").format(size=_format_size(transferred))
    return rpt_("Starting download…")


def push_downloading_toast(info) -> None:
    """The user pressed Restart & Update before the download had finished.

    A forced update keeps its non-dismissible, uncancellable character
    here too — otherwise cancelling the download would be a back door out
    of a toast that is deliberately impossible to dismiss.
    """
    from ...notifications.store import NotificationAction, get_notification_store
    from ..constants import UPDATE_NOTIFICATION_ID
    from .state import get_update_state

    forced = is_forced(info)
    actions = [] if forced else [NotificationAction(
        label=n_("Cancel"), operator="mixar.cancel_update_download", style="secondary",
    )]

    get_notification_store().push(
        type_str="update",
        title=rpt_("Downloading Mixar {version}").format(version=info.latest_version),
        body=(
            f"{_download_body(get_update_state())}\n"
            + rpt_("Mixar will restart to finish updating.")
        ),
        priority="critical" if forced else "normal",
        actions=actions,
        ttl_ms=0,
        id=UPDATE_NOTIFICATION_ID,
        dismissible=not forced,
    )


def push_update_available_toast(info) -> None:
    """Push the sticky update toast for the current install state.

    One toast id, one renderer: whichever of "available", "ready to
    install", "downloading" or "download failed" is true right now
    decides the wording and the buttons.  Dismissal is the only way out
    and it is per-session; what stops the toast returning on the next
    launch is the announcement record, not a user choice.
    Forced/unsupported updates are non-dismissible — the only way
    forward is to update.
    """
    from ...notifications.store import NotificationAction, get_notification_store
    from ..constants import UPDATE_NOTIFICATION_ID, InstallState
    from .state import get_update_state

    state = get_update_state()
    install_state = state.install_state

    if install_state is InstallState.DOWNLOADING and state.install_requested:
        push_downloading_toast(info)
        tag_topbar_redraw()
        return None

    from .install_gate import is_waiting

    if install_state is InstallState.READY and is_waiting():
        push_background_wait_toast()
        return None

    forced = is_forced(info)
    # IDLE counts when the release ships a verifiable installer and nothing
    # has ruled self-install out — that is the state after a cancelled
    # download, and with auto_download off. Offering the browser there would
    # strand the user on the one path we are trying to replace; the button
    # restarts the download instead (see install_flow.plan_restart).
    can_self_install = install_state in (
        InstallState.READY, InstallState.DOWNLOADING, InstallState.INSTALLING,
    ) or (
        (install_state is InstallState.IDLE
         or (install_state is InstallState.FAILED and state.install_retryable))
        and not state.blocked_reason
        and bool(info.download_url and info.download_sha256)
    )

    if install_state is InstallState.READY:
        title = n_("Mixar Update Ready")
        body = rpt_("Version {version} is ready to install.").format(version=info.latest_version)
    else:
        # No percentage here, deliberately. Staging runs silently in the
        # background (the topbar badge is hidden until the installer is
        # ready) and the user has not asked to wait on it. Progress
        # belongs in the toast only once the user has pressed Restart &
        # Update and is actually waiting — see push_downloading_toast.
        title = n_("Mixar Update Required") if forced else n_("Mixar Update Available")
        body = rpt_("Version {version} is available.").format(version=info.latest_version)

    if forced:
        body += " " + rpt_("This update is required to continue using Mixar.")
    if can_self_install:
        body += " " + rpt_("Mixar will restart to apply it.")
    if info.changelog_summary:
        body += f"\n{info.changelog_summary}"
    # The reason the primary button fell back to the browser. Without it a
    # failed background download is indistinguishable from a release that
    # never supported self-install — invisible unless a console is open.
    if install_state is InstallState.FAILED and state.install_error:
        body += "\n" + rpt_("{error} — use Download to update via your browser.").format(
            error=rpt_(state.install_error))

    actions = []
    if can_self_install:
        actions.append(NotificationAction(
            label=n_("Retry") if install_state is InstallState.FAILED else n_("Restart & Update"),
            operator="mixar.restart_to_update",
            style="primary",
        ))
    else:
        actions.append(NotificationAction(
            label=n_("Download"), operator="mixar.open_downloads_page", style="primary",
        ))

    if install_state is InstallState.FAILED and can_self_install:
        actions.append(NotificationAction(
            label=n_("Download"), operator="mixar.open_downloads_page", style="secondary",
        ))

    get_notification_store().push(
        type_str="update",
        title=title,
        body=body,
        priority="critical" if forced else "normal",
        actions=actions,
        ttl_ms=0,
        id=UPDATE_NOTIFICATION_ID,
        dismissible=not forced,
    )
    logger.info(
        "Pushed update toast for v%s (install_state=%s)",
        info.latest_version, install_state.value,
    )
    tag_topbar_redraw()
    return None


def push_install_aborted_toast() -> None:
    """Mixar was asked to quit for an update and didn't.

    The helper has been killed and the staged installer is intact, so the
    honest message is "nothing happened, click again" — not an error the
    user has to interpret.
    """
    from ...notifications.store import NotificationAction, get_notification_store
    from ..constants import UPDATE_NOTIFICATION_ID
    from .state import get_update_state

    info = get_update_state().update_info
    if info:
        retry = rpt_("Click Restart & Update to install {version} again.").format(
            version=info.latest_version)
    else:
        retry = rpt_("Click Restart & Update to install again.")

    get_notification_store().push(
        type_str="warning",
        title=n_("Update paused"),
        body=rpt_("Mixar didn't close, so the update was not installed.") + "\n" + retry,
        priority="normal",
        actions=[NotificationAction(
            label=n_("Restart & Update"), operator="mixar.restart_to_update",
            style="primary",
        )],
        ttl_ms=0,
        id=UPDATE_NOTIFICATION_ID,
        dismissible=True,
    )
    tag_topbar_redraw()


def refresh_update_toast() -> None:
    """Re-render the update toast in place, if it is on screen.

    Called whenever install state moves.  A toast the user dismissed
    stays dismissed — re-pushing it on every progress tick would make it
    impossible to get rid of.
    """
    from ...notifications.store import get_notification_store
    from ..constants import UPDATE_NOTIFICATION_ID
    from .state import get_update_state

    state = get_update_state()
    info = state.update_info
    if info is None:
        return

    if get_notification_store().contains(UPDATE_NOTIFICATION_ID):
        push_update_available_toast(info)
    else:
        tag_topbar_redraw()


def push_up_to_date_toast() -> None:
    """Feedback for an interactive check that found no update."""
    from ...notifications.store import get_notification_store
    from ..constants import UPDATE_NOTIFICATION_ID
    from .update_checker import get_current_version

    get_notification_store().push(
        type_str="success",
        title=n_("Mixar is up to date"),
        body=rpt_("You're running the latest version ({version}).").format(
            version=get_current_version()),
        priority="normal",
        ttl_ms=6000,
        id=UPDATE_NOTIFICATION_ID,
    )


def push_check_failed_toast() -> None:
    """Feedback for an interactive check that could not reach the server."""
    from ...notifications.store import get_notification_store
    from ..constants import UPDATE_NOTIFICATION_ID

    get_notification_store().push(
        type_str="error",
        title=n_("Could not check for updates"),
        body=n_("Check your internet connection and try again."),
        priority="normal",
        ttl_ms=6000,
        id=UPDATE_NOTIFICATION_ID,
    )


def push_close_apps_toast(apps) -> None:
    """Restart & Update found programs the user must close first.

    Installing over them would end in "restart Windows" at best and the old
    build relaunching at worst, so nothing was started; the user closes them
    and clicks again. *apps* are ``(kind, name, ...)`` holders from
    ``win_processes`` (the user-closable kinds); each line is shown once.
    """
    from ...notifications.store import NotificationAction, get_notification_store
    from ..constants import UPDATE_NOTIFICATION_ID
    from . import win_processes

    lines = []
    for kind, name, *_ in apps:
        if kind == win_processes.MIXAR_WINDOW:
            line = rpt_("Another Mixar window")
        elif kind == win_processes.CONNECTOR and name:
            line = rpt_("{app} (using the Mixar connector)").format(app=name)
        elif kind == win_processes.CONNECTOR:
            line = rpt_("An AI app using the Mixar connector")
        else:
            line = name
        if line not in lines:
            lines.append(line)

    get_notification_store().push(
        type_str="warning",
        title=n_("Close other apps to update"),
        body=(
            rpt_("Windows can't replace Mixar's files while these are using them:")
            + "".join(f"\n• {line}" for line in lines)
            + "\n" + rpt_("Close them, then click Restart & Update.")
        ),
        priority="normal",
        actions=[NotificationAction(
            label=n_("Restart & Update"), operator="mixar.restart_to_update",
            style="primary",
        )],
        ttl_ms=0,
        id=UPDATE_NOTIFICATION_ID,
        dismissible=True,
    )
    tag_topbar_redraw()


def push_background_wait_toast() -> None:
    """Restart & Update is waiting for Mixar's own background work.

    Mixar stays usable meanwhile and the update continues by itself
    (``install_gate``). Not dismissible: a hidden wait would end in a quit
    the user never saw coming, so Cancel is the way out.
    """
    from ...notifications.store import NotificationAction, get_notification_store
    from ..constants import OP_CANCEL_UPDATE_WAIT, UPDATE_NOTIFICATION_ID
    from .install_gate import waiting_for

    get_notification_store().push(
        type_str="update",
        title=n_("Finishing background work"),
        body=rpt_("The update starts when this work finishes: {work}.").format(work=waiting_for()),
        priority="normal",
        actions=[NotificationAction(
            label=n_("Cancel"), operator=OP_CANCEL_UPDATE_WAIT, style="secondary",
        )],
        ttl_ms=0,
        id=UPDATE_NOTIFICATION_ID,
        dismissible=False,
    )
    tag_topbar_redraw()


def push_background_busy_toast(work):
    from ...notifications.store import NotificationAction, get_notification_store
    from ..constants import UPDATE_NOTIFICATION_ID

    get_notification_store().push(
        type_str="warning",
        title=n_("Update paused"),
        body=rpt_("Still running: {work}. Click Restart & Update when it finishes.").format(work=work),
        actions=[NotificationAction(label=n_("Restart & Update"), operator="mixar.restart_to_update",
                                    style="primary")],
        ttl_ms=0, id=UPDATE_NOTIFICATION_ID,
    )
    tag_topbar_redraw()


def push_finishing_update_toast() -> None:
    """This launch found an update still being installed and is quitting.

    No actions: the app closes a few seconds later, and the helper opens
    the updated Mixar when it is done.
    """
    from ...notifications.store import get_notification_store
    from ..constants import UPDATE_NOTIFICATION_ID

    get_notification_store().push(
        type_str="update",
        title=n_("Mixar is finishing an update"),
        body=n_("It will reopen automatically when it's done."),
        priority="normal",
        ttl_ms=0,
        id=UPDATE_NOTIFICATION_ID,
        dismissible=False,
    )


def report_previous_update_result() -> None:
    """Tell the user what happened to an update we started last session.

    Called once at startup; the logic lives in :mod:`result_report`.
    """
    from .result_report import report_previous_update_result as _report

    _report()


def _push_update_outcome_toast(type_str, title, body, ttl_ms=0) -> None:
    from ...notifications.store import NotificationAction, get_notification_store
    from ..constants import UPDATE_NOTIFICATION_ID

    actions = None
    if type_str == "error":
        actions = [NotificationAction(
            label=n_("Download"), operator="mixar.open_downloads_page", style="primary",
        )]

    get_notification_store().push(
        type_str=type_str,
        title=title,
        body=body,
        priority="normal",
        actions=actions,
        ttl_ms=ttl_ms,
        id=UPDATE_NOTIFICATION_ID,
    )
