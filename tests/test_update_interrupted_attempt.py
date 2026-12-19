# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""An update attempt a shutdown or logout stopped (#2200).

A Windows helper that died before its terminal result (``helper_died`` after
its ``started`` record, ``no_result`` before it) is reported like macOS's
``interrupted``: the ``update.install_result`` event, and nothing else. No
toast, no failure toward ``SILENT_INSTALL_MAX_FAILURES``, nothing learned, so
the staged update still installs at the next quit. Also pins the helper's
retried result publication and the version it reports.
"""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "src" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from mixar.modules.testing.mock_bpy import install_bpy_mock

install_bpy_mock()

for _name in ("blf", "gpu", "gpu.state", "gpu.shader", "gpu_extras", "gpu_extras.batch"):
    sys.modules.setdefault(_name, MagicMock(name=_name))

sys.modules.setdefault(
    "mixar.modules.common.utils.mixie_space_utils",
    MagicMock(name="mixie_space_utils"),
)

import pytest

from mixar.modules.common.analytics import update_events
from mixar.modules.common.notifications.store import get_notification_store
from mixar.modules.common.updates.constants import (
    HELPER_VERSION,
    SILENT_INSTALL_MAX_FAILURES,
    UPDATE_NOTIFICATION_ID,
)
from mixar.modules.common.updates.core import (
    app_paths,
    install_flow,
    install_gate,
    install_marker,
    result_owner,
    result_report,
    silent_install,
    staged_record,
    staging,
    update_checker,
    win_installer,
)

INSTALL_DIR = r"C:\Users\ana\AppData\Local\Programs\Mixar"


def setup_function(_fn):
    get_notification_store().clear_all()


def _update_toast():
    return next((item for item in get_notification_store().get_visible()
                 if item.id == UPDATE_NOTIFICATION_ID), None)


def _staged(tmp_path):
    directory = tmp_path / "staging"
    directory.mkdir()
    msi = directory / "Mixar-4.5.5.msi"
    msi.write_bytes(b"MIXAR_QA_ONLY")
    assert staged_record.write_ready(
        str(directory), version="4.5.5", installer_path=str(msi), installer_type="msi",
        download_url="", sha256="", verified=True, signer="ab", target=INSTALL_DIR)
    return str(directory), msi


def _reports(capture):
    return [call.args[1] for call in capture.call_args_list
            if call.args[0] == "update.install_result"]


@pytest.mark.parametrize("stage, reason, shown", [
    ("helper_died", "helper_died", False),
    ("no_result", "no_result", False),
    ("interrupted", "interrupted", False),
    # A real failure still toasts, counts and learns.
    ("install", "msi_error", True),
])
def test_only_a_real_failure_is_shown_counted_or_learned(tmp_path, monkeypatch, stage, reason, shown):
    directory, _ = _staged(tmp_path)
    result = {"version": "4.5.5", "stage": stage, "exit": "1603" if stage == "install" else "",
              "attempt_id": "a1", "staging_dir": directory, "elevation": "fallback"}
    monkeypatch.setattr(install_flow, "read_previous_result", lambda: result)
    monkeypatch.setattr(update_checker, "get_runtime_version", lambda: "4.5.2")
    monkeypatch.setattr(result_report, "_running_binary", lambda: INSTALL_DIR + r"\mixar.exe")
    monkeypatch.setattr(result_report, "_install_kind", lambda: "msi")
    with patch.object(update_events, "capture") as capture, \
            patch.object(result_report, "_learn") as learn:
        result_report.report_previous_update_result()

    assert [(row["outcome"], row["failure_reason"]) for row in _reports(capture)] == [
        ("failed", reason)]
    assert (_update_toast() is not None) is shown
    assert silent_install.failure_count(staged_record.read(directory)) == int(shown)
    assert learn.called is shown


_FULL_START = ("version=4.5.5\nstage=started\nexit=pending\nfrom_version=4.5.1\n"
               "attempt_id={attempt}\nhelper_version=8\ntrigger=quit\nwait_s=0\n")


@pytest.mark.parametrize("started", [
    "",  # died before its start record: no_result
    "version=4.5.5\nstage=started\nattempt_id={attempt}\ntrigger=quit\n",  # no versions
    _FULL_START,
])
def test_shutdowns_mid_install_leave_the_update_to_install_at_the_next_quit(
        tmp_path, monkeypatch, started):
    directory, msi = _staged(tmp_path)
    monkeypatch.setattr(staging, "_is_windows", lambda: True)
    monkeypatch.setattr(staging, "existing_staging_dirs", lambda: [directory])
    monkeypatch.setattr(staging, "resolve_staging_dir", lambda: staging.StagingDir(directory, True))
    monkeypatch.setattr(install_marker, "process_identity", lambda pid: (False, None))
    monkeypatch.setattr(result_owner, "own_attempt", lambda attempt: attempt in ("a1", "a2"))
    monkeypatch.setattr(update_checker, "get_runtime_version", lambda: "4.5.2")
    monkeypatch.setattr(app_paths, "running_target", lambda: INSTALL_DIR)
    monkeypatch.setattr(result_report, "_install_kind", lambda: "msi")

    with patch.object(update_events, "capture") as capture, \
            patch.object(result_report, "_learn") as learn:
        # Two quits with the update staged, each helper stopped by a shutdown.
        for attempt in ("a1", "a2"):
            assert install_marker.write(directory, 4242, "4.5.5", attempt, INSTALL_DIR, trigger="quit")
            if started:
                Path(staging.result_path(directory)).write_text(started.format(attempt=attempt))
            assert install_marker.check_startup("4.5.2", INSTALL_DIR) is None
            result_report.report_previous_update_result()

    reason = "helper_died" if started else "no_result"
    # The start record's own fields win; missing ones are this copy's (item 4).
    versions = ("4.5.1", 8) if started == _FULL_START else ("4.5.2", HELPER_VERSION)
    assert [(row["attempt_id"], row["outcome"], row["failure_reason"], row["trigger"],
             (row["from_version"], row["helper_version"])) for row in _reports(capture)] == [
        (attempt, "failed", reason, "quit", versions) for attempt in ("a1", "a2")]
    assert _update_toast() is None
    assert not learn.called

    # Still staged, nothing counted, nothing left unread: the next quit installs it.
    record = staged_record.read(directory)
    assert record["version"] == "4.5.5" and msi.exists()
    assert silent_install.failure_count(record) == 0 < SILENT_INSTALL_MAX_FAILURES
    assert not staging.has_unread_attempt(directory, INSTALL_DIR)
    monkeypatch.setattr(install_gate, "silent_blocker", lambda eligibility: "")
    eligibility = MagicMock(location=SimpleNamespace(needs_elevation=False))
    assert silent_install.install_refusal(eligibility, record) == ""


# ---------------------------------------------------------------------------
# The helper's result publication (Windows batch text)
# ---------------------------------------------------------------------------


def _script():
    return win_installer.build_script(installer_path="test.msi", staging_dir=".", version="4.5.5",
                                      pid=42, relaunch_candidates=[], require_signature=False)


def _publish(script, moves, published="1"):
    """Run the ``:result`` subroutine as cmd.exe would. *moves* are the
    ``move`` outcomes in order; returns (published, tries, waits). Any line
    it does not know fails the test, so the model cannot drift from the text."""
    lines = [line.strip() for line in script[script.index("\n:result\n") + 1:].splitlines()]
    labels = {line[1:].lower(): index for index, line in enumerate(lines) if line.startswith(":")}
    env, outcomes, tries, waits, errorlevel, index = {"RESULT_PUBLISHED": published}, list(moves), 0, 0, 0, 0
    while True:
        line, index = lines[index], index + 1
        words = line.split()
        if line.startswith((":", "rem ", ">")):
            continue
        if line == 'move /y "%RESULTTMP%" "%RESULT%" >nul':
            tries += 1
            errorlevel = 0 if outcomes.pop(0) else 1
            continue
        if line == '"%SYS32%\\ping.exe" -n 2 127.0.0.1 >nul':
            waits += 1
            continue
        if line.startswith('set "') and line.endswith('"') and "=" in line:
            name, value = line[5:-1].split("=", 1)
            env[name] = value
            continue
        if words[:2] == ["set", "/a"]:
            if "+=" in words[2]:
                name, value = words[2].split("+=")
                env[name] = int(env[name]) + int(value)
            else:
                name, value = words[2].split("=")
                env[name] = int(value)
            continue
        if words[:3] == ["if", "not", "errorlevel"] and words[4] == "goto":
            target = words[5] if errorlevel < int(words[3]) else None
        elif words[0] == "if" and words[2] == "GEQ" and words[4] == "goto":
            target = words[5] if int(env[words[1].strip("%")]) >= int(words[3]) else None
        elif words[0] == "goto":
            target = words[1]
        else:
            raise AssertionError(f"unmodelled line in :result: {line}")
        if target == ":eof":
            return env.get("RESULT_PUBLISHED") == "1", tries, waits
        if target:
            index = labels[target.lower()] + 1


@pytest.mark.parametrize("moves, expected", [
    ([True], (True, 1, 0)),
    ([False, False, True], (True, 3, 2)),
    ([False] * 4 + [True], (True, 5, 4)),
    # Five failed tries end it: no sixth, and an earlier publication is forgotten.
    ([False] * 5 + [True], (False, 5, 4)),
])
def test_result_move_is_retried_and_only_a_landed_move_publishes(moves, expected):
    script = _script()
    assert _publish(script, moves) == expected
    assert script.count('RESULT_PUBLISHED=1') == 1
    lines = script.splitlines()
    move = lines.index('move /y "%RESULTTMP%" "%RESULT%" >nul')
    # errorlevel is read on the very next line, before anything can reset it.
    assert lines[move + 1] == "if not errorlevel 1 goto resultmoved"


def test_helper_labels_are_unique():
    """cmd.exe jumps to the first label of a name: a duplicate would loop."""
    labels = [line.split()[0].lower() for line in _script().splitlines() if line.startswith(":")]
    assert len(labels) == len(set(labels))


def test_helper_version_counts_the_started_record_and_retried_publication():
    assert HELPER_VERSION == 9
    assert "helper_version=9" in _script()
