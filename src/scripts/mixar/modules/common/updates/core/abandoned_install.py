# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

import os

from mixar.config.logging_config import get_logger

from ..constants import HELPER_LOG_NAME, HELPER_VERSION
from . import app_paths, install_marker, installer, result_owner, staging, update_checker

logger = get_logger(__name__)


def _log_interruption(directory, attempt, reason):
    path = os.path.join(directory, HELPER_LOG_NAME)
    try:
        with open(path, "rb") as log:
            log.seek(0, os.SEEK_END)
            log.seek(max(0, log.tell() - 1024))
            tail = log.read().decode(errors="replace").strip()
    except OSError:
        tail = ""
    logger.warning("Update attempt %s ended with %s. Helper log %s: %s",
                   attempt, reason, path, tail or "(no entries)")


def read_windows_result(directory, accept):
    marker = install_marker.read(directory)
    if not marker:
        if os.path.lexists(install_marker.marker_path(directory)):
            return None  # temporarily unreadable
        return installer.consume_result(directory, accept=accept)
    attempt = marker.get("attempt_id")
    target = marker.get("target_version")
    if not attempt or not target or not marker.get("target"):
        return installer.consume_result(directory, accept=accept)
    if not result_owner.own_attempt(attempt) or not install_marker.same_copy(
            marker["target"], app_paths.running_target()):
        return None

    # The startup wait has an age limit. Reporting death needs actual process evidence,
    # including for an unusually long install and when Windows reuses the helper PID.
    if install_marker._liveness(marker, now=marker.get("written_at")) is not False:
        return None
    running = update_checker.get_runtime_version()
    if not running:
        return None
    result = installer.read_result(directory)
    if result is None and os.path.lexists(staging.result_path(directory)):
        return None  # allow a temporarily unreadable terminal result to be read later
    if result and result.get("attempt_id") and result["attempt_id"] != attempt:
        if result.get("stage") != "started":
            return installer.consume_result(directory, accept=accept)
        result = None  # An earlier helper's start is no evidence that this one ran.
    try:
        # Only the launch that removes this attempt's marker may synthesize its failure.
        os.remove(install_marker.marker_path(directory))
    except OSError:
        return None
    if result and result.get("stage") not in (None, "", "started") and result.get("exit"):
        return installer.consume_result(directory, accept=accept)
    if result:
        try:
            os.remove(staging.result_path(directory))
        except OSError:
            logger.debug("Could not remove the old helper start record", exc_info=True)
    if installer._same_version(target, running) or not update_checker.is_newer(target, running):
        return None

    reason = "helper_died" if result else "no_result"
    _log_interruption(directory, attempt, reason)
    record = dict(result or {"trigger": marker.get("trigger")}, version=target, attempt_id=attempt,
                  stage=reason, exit="")
    # This copy started the helper (own attempt, same copy, still older than the target),
    # so a field its start record lacks is this copy's version and helper version.
    record["from_version"] = record.get("from_version") or running
    record["helper_version"] = record.get("helper_version") or str(HELPER_VERSION)
    return record
