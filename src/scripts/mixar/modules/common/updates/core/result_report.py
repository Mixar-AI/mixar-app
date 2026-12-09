# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Previous Update Result

Read once at startup: what the update helper recorded about the attempt
the last session started, classified by :func:`installer.classify_result`,
shown as one toast with advice for its cause, and reported as
``update.install_result``.
"""

import ntpath
import os

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_, rpt_

from ..constants import MSI_REFUSALS, MSI_SCOPE_ACTIONS, MSI_SCOPE_REASONS
from .toasts import _push_update_outcome_toast

logger = get_logger(__name__)


def _running_binary() -> str:
    try:
        from .app_paths import _binary_path

        return _binary_path()
    except Exception:  # noqa: BLE001 - diagnostics only
        return ""


def _files_pending_reboot(result, binary) -> bool:
    """After a 3010: does Windows still have to replace files in the install?

    Judged on the location the helper recorded, else the running binary's
    directory. One registry read, only for a 3010 and only on Windows.
    """
    if result.get("exit") != "3010" or result.get("stage") != "install":
        return False
    from .pending_renames import files_pending_reboot

    location = result.get("install_location") or (
        ntpath.dirname(binary) if binary else "")
    try:
        return files_pending_reboot(location)
    except Exception:  # noqa: BLE001 - keep the verdict from the version
        logger.warning("Could not check pending file renames", exc_info=True)
        return False


def report_previous_update_result() -> None:
    """Tell the user what happened to an update we started last session.

    Called once at startup.  An install that failed after the app quit is
    otherwise completely silent: the user clicked "Restart & Update", the
    app came back, and nothing changed.
    """
    from .install_flow import read_previous_result
    from .installer import classify_result
    from .update_checker import get_runtime_version

    try:
        result = read_previous_result()
    except Exception:  # noqa: BLE001 - startup must never fail on this
        logger.debug("Could not read the previous update result", exc_info=True)
        return

    if not result:
        return

    target = result.get("version", "")
    running = get_runtime_version() or ""
    binary = _running_binary()
    verdict = classify_result(
        result, running, binary,
        files_pending_reboot=_files_pending_reboot(result, binary),
    )
    outcome, reason = verdict["outcome"], verdict["failure_reason"]

    _capture_result(result, verdict, running)
    if reason in ("interrupted", "helper_died", "no_result"):
        # A logout or shutdown stopped the helper (macOS records it; a Windows
        # helper leaves only its start record, or nothing) and the app is as
        # it was: nothing to act on, count or learn. The update is still
        # staged and installs at the next quit.
        return
    if outcome in ("failed", "no_effect"):
        _count_failure(result.get("staging_dir", ""), target)
    _learn(result, reason, target)

    if outcome == "success":
        _push_update_outcome_toast(
            "success",
            rpt_("Updated to Mixar {version}").format(version=target or running),
            n_("The update was installed successfully."),
            ttl_ms=8000,
        )
        return

    if outcome == "pending_reboot":
        _push_update_outcome_toast(
            "warning", n_("Restart Windows to finish updating"),
            rpt_("Windows will finish installing Mixar {version} when you "
                 "restart your computer.").format(version=target),
        )
        return

    if outcome == "no_effect":
        _push_update_outcome_toast(
            "error", n_("Update didn't take effect"),
            _no_effect_reason(reason, result, running),
        )
        return

    if target:
        body = rpt_("{reason} You can download {version} from the downloads page.").format(
            reason=_failure_reason(result, reason), version=target)
    else:
        body = rpt_("{reason} You can download the update from the downloads page.").format(
            reason=_failure_reason(result, reason))
    _push_update_outcome_toast("error", n_("Update was not installed"), body)


def _learn(result, reason, version) -> None:
    """Remember what a Windows attempt taught, so it is never repeated
    silently (#2079): an installer that refused this copy turns that version
    into a download; a 1625, final or retried with the prompt, means
    installs need the administrator prompt (with the ``DisableMSI`` policy
    seen then); an install that worked without the prompt unlearns that."""
    try:
        from . import win_scope

        if reason == "scope_refused":
            win_scope.remember_refusal(version, result.get("msi_refusal", ""))
        elif reason == "policy_blocked" or result.get("elevation") == "fallback":
            win_scope.remember_user_installs_blocked(_disable_msi())
        elif (result.get("elevation") == "none" and result.get("stage") == "install"
              and result.get("exit") in ("0", "3010")):
            win_scope.forget_user_installs_blocked()
    except Exception:  # noqa: BLE001 - bookkeeping only
        logger.warning("Could not record what the update attempt learned", exc_info=True)


def _disable_msi():
    try:
        from .win_msi import disable_msi_value

        return disable_msi_value()
    except Exception:  # noqa: BLE001 - unknown
        return None


def _count_failure(directory, version) -> None:
    """One more failed attempt at *version*: installs nobody asked for stop
    after ``SILENT_INSTALL_MAX_FAILURES`` (``silent_install``)."""
    if not directory:
        return
    from . import staged_record

    try:
        staged_record.bump(directory, "failures", version)
    except Exception:  # noqa: BLE001 - bookkeeping only
        logger.debug("Could not count the failed update attempt", exc_info=True)


def _as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _basenames(value) -> str:
    """The helper's ``locks=`` line, re-sanitised: basenames, commas only."""
    names = []
    for name in str(value or "").split(","):
        name = "".join(ch for ch in name if ch.isalnum() or ch in "._-")
        if name and name not in names:
            names.append(name)
    return ",".join(names)


def _install_kind() -> str:
    try:
        from .app_paths import get_install_location

        return get_install_location().kind or ""
    except Exception:  # noqa: BLE001 - diagnostics only
        return ""


def _install_scope() -> str:
    """Windows Installer context of the running install (#2079)."""
    if os.name != "nt":
        return ""
    try:
        from .app_paths import get_install_location

        return get_install_location().scope or ""
    except Exception:  # noqa: BLE001 - diagnostics only
        return ""


def _moved_from_program_files():
    if os.name != "nt":
        return None
    try:
        from .win_scope import moved_from_program_files

        return moved_from_program_files()
    except Exception:  # noqa: BLE001 - diagnostics only
        return None


def _capture_result(result, verdict, running) -> None:
    """Close the update funnel: what actually happened on the user's machine.

    Versions, enums, numbers and basenames only; the helper's paths
    (``install_location``, ``relaunch``) never leave the machine.
    """
    relaunch_kind = result.get("relaunch_kind", "")
    scope = _install_scope()
    details = {
        "from_version": result.get("from_version") or None,
        "running_version": running or None,
        "exit_code": _as_int(result.get("exit")),
        "msi_error": _as_int(result.get("msi_error")),
        "failure_reason": verdict["failure_reason"] or None,
        "attempt_id": result.get("attempt_id") or None,
        # Results without the field come from the v1 helper.
        "helper_version": _as_int(result.get("helper_version")) or 1,
        "install_kind": _install_kind() or None,
        # Windows Installer context of the running install, and whether the
        # installed product is the one that moved it out of Program Files.
        "install_scope": scope if scope in ("per_user", "machine") else None,
        "moved_from_program_files": _moved_from_program_files(),
        "msi_refusal": _enum(result.get("msi_refusal"), MSI_REFUSALS),
        # Where the installer put Mixar and the fact that decided it (helper v8).
        "install_decision": _enum(result.get("scope_action"), MSI_SCOPE_ACTIONS),
        "install_decision_reason": _enum(result.get("scope_reason"), MSI_SCOPE_REASONS),
        "elevation": _enum(result.get("elevation"), ("none", "runas", "fallback")),
        "installed_version": result.get("installed_version") or None,
        "relaunch_matched": verdict["relaunch_matched"],
        "relaunch_kind": relaunch_kind if relaunch_kind in (
            "registry", "candidate", "fallback", "none", "skipped") else None,
        "locking_processes": _basenames(result.get("locks")) or None,
        "wait_s": _as_int(result.get("wait_s")),
        # Helpers before install-on-quit only ever ran from the click.
        "trigger": _trigger(result.get("trigger")),
    }
    try:
        from ...analytics.update_events import capture_update_result

        capture_update_result(
            result.get("version", ""), verdict["outcome"], result.get("stage", ""),
            details=details,
        )
    except Exception:  # noqa: BLE001 - telemetry is fail-open
        logger.debug("Update result telemetry failed", exc_info=True)


def _enum(value, allowed):
    return value if value in allowed else None


def _trigger(value) -> str:
    from ..constants import TRIGGER_CLICK, TRIGGERS

    return value if value in TRIGGERS else TRIGGER_CLICK


def _no_effect_reason(reason, result, running) -> str:
    """The installer said it finished, yet another build is running."""
    target = result.get("version", "")
    if reason == "msi_not_upgraded":
        return rpt_("Windows still lists Mixar {installed} as installed. Download "
                    "{target} from the downloads page and run the installer.").format(
            installed=result.get("installed_version", ""), target=target)
    if reason == "old_copy_relaunched":
        return rpt_("Mixar {target} was installed, but this copy ({running}) runs from "
                    "another folder. Open Mixar from the Start menu instead.").format(
            target=target, running=running or "?")
    if not running:
        return rpt_("Mixar {target} was installed, but the running version could not "
                    "be confirmed.").format(target=target)
    return rpt_("Mixar {target} was installed but version {running} started. "
                "Reinstall from the downloads page.").format(target=target, running=running)


def _failure_reason(result, reason="") -> str:
    """One human sentence, with what to do, for a helper failure record."""
    stage = result.get("stage", "")
    if reason == "locked":
        names = _basenames(result.get("locks")).replace(",", ", ")
        return rpt_("Other programs were still using Mixar's files ({names}). Close "
                    "other Mixar windows and any AI app using the Mixar connector, "
                    "then try again.").format(names=names or "?")
    if stage == "wait":
        return rpt_("Mixar was still running when the installer tried to start.")
    if stage == "verify":
        return rpt_("The downloaded installer failed its signature check.")
    if stage in ("mount", "unpack"):
        return rpt_("The downloaded installer could not be opened.")
    if stage in ("copy", "swap"):
        return rpt_("Mixar could not be replaced on disk.")
    if reason == "uac_declined":
        return rpt_("The installation was cancelled at the administrator prompt. "
                    "Choose Yes when Windows asks, to install the update.")
    if reason == "another_install":
        return rpt_("Another installation was in progress. Wait for it to finish or "
                    "restart Windows, then try again.")
    if reason == "policy_blocked":
        return rpt_("Windows on this computer allows installing only with an "
                    "administrator. Click Restart & Update and accept the Windows prompt, "
                    "or ask your administrator.")
    if reason == "scope_refused":
        return _refusal_reason(result.get("msi_refusal", ""))
    if stage == "install":
        code = result.get("msi_error") or result.get("exit", "")
        return rpt_("Windows Installer reported error {code}. Restart Windows, then "
                    "try again.").format(code=code or "?")
    return rpt_("The installer did not finish.")


def _refusal_reason(refusal) -> str:
    """The installer refused this copy before changing anything (#2079)."""
    if refusal == "machine":
        return rpt_("Mixar is installed for all users of this computer, so its "
                    "administrator installs updates (with ALLUSERS=1).")
    if refusal == "needs_admin":
        return rpt_("Moving Mixar out of Program Files needs an administrator once. "
                    "Nothing was changed.")
    return rpt_("The installer could not update this copy of Mixar. Nothing was changed.")
