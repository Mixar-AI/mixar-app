# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Destructive session pass. All entry points run under both writer locks."""

import json
import os
import re
import shutil
import uuid

from ..constants import CAT_UNDO, PENDING_SCRIPTS_FILE, SCRIPTS_SUBDIR
from . import prune_scan
from .store_io import replacement


def _script_name(rec):
    path = rec.get("script_file")
    if not isinstance(path, str):
        return None
    folder, name = os.path.split(os.path.normpath(path))
    if folder == SCRIPTS_SUBDIR and name.endswith(".py") and not os.path.splitdrive(name)[0]:
        return name
    return None


def _delete_pending(folder, pending, names):
    # Leave the journal intact on failure. Missing targets are idempotent.
    failure = None
    for name in names:
        try:
            os.remove(os.path.join(folder, SCRIPTS_SUBDIR, name))
        except FileNotFoundError:
            pass
        except OSError as exc:
            failure = exc
    if failure:
        raise failure
    os.remove(pending)


def retry_scripts(path, pending):
    """A crash may have left the deletion intent but not committed the rewrite."""
    with open(pending, "rb") as f:
        names = set(json.load(f))
    names = {name for name in names if os.path.basename(name) == name and name.endswith(".py")}
    with open(path, "rb") as src:
        for line in src:
            rec = prune_scan.parse_row(line)
            if rec is not None:
                names.discard(_script_name(rec))
    _delete_pending(os.path.dirname(path), pending, names)


def _plan(path, cutoff, undo_cutoff):
    """Return whole-session row count, zero for no change, or None for a rewrite."""
    parsed = expired = 0
    foreign = False
    undo_only = True
    with open(path, "rb") as src:
        for line in src:
            rec = prune_scan.parse_row(line)
            if rec is None:
                foreign |= bool(line.strip())
            else:
                parsed += 1
                ts = prune_scan.row_time(rec)
                expired += ts < cutoff
                undo_only &= rec.get("category") == CAT_UNDO and ts < undo_cutoff
            if expired and (foreign or (not undo_only and parsed > expired)):
                return None
    if not foreign and (undo_only or parsed == expired):
        return parsed
    return None if expired else 0


def is_remnant(name):
    # This prefix is outside the alphabet used for session IDs.
    return re.fullmatch(r"~discard-[0-9a-f]{32}", name) is not None


def _remove_tree(folder):
    shutil.rmtree(folder)
    try:
        os.stat(folder)
    except FileNotFoundError:
        return
    raise OSError("History directory still exists")


def remove_remnant(folder, stats):
    _remove_tree(folder)
    stats["removed_sessions"] += 1


def _remove_session(folder, path, whole, stats):
    try:
        _remove_tree(folder)
    except OSError:
        # The log may already be gone. Separate leftovers from any future
        # session reusing this ID so a retry cannot delete its new scripts.
        try:
            os.stat(path)
        except FileNotFoundError:
            stats["removed_records"] += whole
            os.rename(folder, os.path.join(os.path.dirname(folder), "~discard-" + uuid.uuid4().hex))
        raise
    stats["removed_sessions"] += 1
    stats["removed_records"] += whole


def apply(path, cutoff, undo_cutoff, stats):
    folder = os.path.dirname(path)
    before = os.stat(path)
    whole = _plan(path, cutoff, undo_cutoff)
    if whole is not None:
        if whole:
            _check_unchanged(path, before)
            _remove_session(folder, path, whole, stats)
        return

    pending = os.path.join(folder, PENDING_SCRIPTS_FILE)
    scripts = set()
    dropped = 0
    with replacement(path) as dst:
        with open(path, "rb") as src:
            for line in src:
                rec = prune_scan.parse_row(line)
                if rec is not None and prune_scan.row_time(rec) < cutoff:
                    dropped += 1
                    name = _script_name(rec)
                    if name:
                        scripts.add(name)
                else:
                    dst.write(line)
        _check_unchanged(path, before)
        if scripts:
            # Persist the intent before publication so even a failed unlink is retryable.
            with replacement(pending) as journal:
                journal.write(json.dumps(sorted(scripts)).encode())
    stats["rewritten"] += 1
    stats["removed_records"] += dropped
    if scripts:
        _delete_pending(folder, pending, scripts)


def _check_unchanged(path, before):
    # A writer that timed out can still append while we stream.
    if prune_scan.fingerprint(os.stat(path)) != prune_scan.fingerprint(before):
        raise OSError("History changed during prune")
