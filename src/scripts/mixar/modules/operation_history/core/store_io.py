# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Coordination and atomic publication for the local history store."""

from contextlib import contextmanager
import errno
import os
import tempfile
import time

from ..constants import LOCK_TIMEOUT_SECONDS

# Reserved for atomic publication. No session ID can have this prefix.
_TEMP_PREFIX = "~history-replace-"


def _try_lock(fd):
    if os.name == "nt":
        import msvcrt
        # Byte zero is valid even past EOF. A second open in this process
        # also conflicts. LK_NBLCK leaves the wait budget to _acquire.
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _open_lock(base, name):
    path = os.path.join(base, name)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
    try:
        return os.open(path, flags, 0o600)
    except FileNotFoundError:
        os.makedirs(base, exist_ok=True)
        return os.open(path, flags, 0o600)


def _acquire(fd):
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    while True:
        try:
            _try_lock(fd)
            return True
        except OSError as exc:
            left = deadline - time.monotonic()
            # CPython exposes CRT errno here. ERROR_LOCK_VIOLATION maps
            # to EACCES. EDEADLOCK is for the CRT's blocking modes only.
            held = exc.errno == errno.EACCES if os.name == "nt" else exc.errno in (
                errno.EAGAIN, errno.EWOULDBLOCK,
            )
            if left <= 0 or not held:
                return False
            time.sleep(min(left, 0.01))


@contextmanager
def exclusive(base, name):
    """Yield whether the kernel granted ownership within the wait budget.

    Keep the inode stable even while idle. Close or process death releases
    ownership, so an abandoned file is immediately reusable without guessing
    whether a PID is alive or an old timestamp represents a slow writer.
    """
    try:
        fd = _open_lock(base, name)
    except OSError:
        yield False
        return
    try:
        acquired = _acquire(fd)
        try:
            yield acquired
        finally:
            if acquired and os.name == "nt":
                # Closing alone can defer the unlock until kernel cleanup.
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)


def remove_abandoned(entry):
    """Only the prune gate owner creates replacements, so none here are live."""
    if (entry.name.startswith(_TEMP_PREFIX) and entry.name.endswith(".tmp")
            and entry.is_file(follow_symlinks=False)):
        os.remove(entry.path)


@contextmanager
def replacement(path):
    """Publish only a closed, complete file on the destination filesystem."""
    tmp = tempfile.NamedTemporaryFile(dir=os.path.dirname(path), delete=False,
                                      prefix=_TEMP_PREFIX, suffix=".tmp")
    try:
        with tmp:
            yield tmp
        # A Windows reader or timed-out appender can deny delete sharing.
        # Propagate that failure so the original stays put and the sweep
        # remains unmarked. Never unlink a busy destination to force a swap.
        os.replace(tmp.name, path)
    except BaseException:
        try:
            os.remove(tmp.name)
        except OSError:
            pass  # The next sweep also handles failed unlink and abrupt exit.
        raise
