# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Require author-only walks and atomic refusals in an isolated process per history."""

import os
import re
import subprocess

import pytest

from test_undo_isolation import BINARY, HERE

pytestmark = pytest.mark.skipif(BINARY is None, reason="set MIXAR_APP to a built Mixar executable")


def replay(tmp_path, case, *, windowed=False, reference=False, witness=False):
    if windowed and os.getenv("MIXAR_QA_WINDOWED") != "1":
        pytest.skip("set MIXAR_QA_WINDOWED=1 with an available desktop")
    script = (HERE.parent / "qa/undo_shared_collection_e2e.py" if windowed else
              HERE / "undo_lab_shared_collection.py")
    env = dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path), BLENDER_USER_RESOURCES=str(tmp_path),
               MIXAR_OPERATION_HISTORY_DIR=str(tmp_path / "history"), MIXAR_UNDO_LAB_OUT=str(tmp_path),
               MIXAR_PER_TAB_UNDO="1", MIXAR_UNDO_VERIFY="1", MIXAR_UNDO_VERIFY_USERS="1",
               MIXAR_UNDO_REFERENCE=str(int(reference)), MIXAR_DEG_VERIFY="1")
    command = [str(BINARY), *([] if windowed else ["--background"]), "--factory-startup",
               "--disable-autoexec", "--offline-mode", "--python-exit-code", "1",
               "--python", str(script), "--", case]
    proc = subprocess.run(command, env=env, timeout=180, text=True, errors="replace",
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    log = proc.stdout
    assert proc.returncode == 0 and f"SHARED_OK {case}" in log, log[-5000:]
    assert "result=mismatch" not in log and not re.search(r"UNDO_USERS errors=[1-9]", log), log[-5000:]
    if windowed:
        assert (tmp_path / "observer.png").stat().st_size > 0
        if witness:
            assert (tmp_path / "witness.png").stat().st_size > 0
    return log


@pytest.mark.parametrize("case", ["duplicate", "add", "unrelated", "delete", "delete_data"])
def test_only_the_author_changes_shared_membership(tmp_path, case):
    log = replay(tmp_path, case)
    assert "UNDO_LINKS result=ok" in log and "UNDO_USERS errors=0" in log, log[-3000:]


@pytest.mark.parametrize("windowed,reference", [(False, False), (False, True), (True, False)])
@pytest.mark.parametrize("case", [
    "churn", "master_parent", "parent_material", "shared_parent", "two_observers", "dual_link",
])
def test_all_eighteen_presses_restore_the_original_objects(tmp_path, windowed, reference, case):
    log = replay(tmp_path, case, windowed=windowed, reference=reference, witness=case == "two_observers")
    assert log.count("SHARED_PRESS ") == 18, log[-3000:]


@pytest.mark.parametrize("windowed", [False, True])
@pytest.mark.parametrize("case", ["chain", "link_from_author"])
def test_parent_chain_and_actual_collection_links_follow_their_authors(tmp_path, case, windowed):
    replay(tmp_path, "dependency_" + case, windowed=windowed, witness=case == "chain")


@pytest.mark.parametrize("windowed", [False, True])
@pytest.mark.parametrize("case", ["parent", "parent_with_orphan", "orphan", "orphan_object"])
def test_shared_child_allows_parenting_but_spanning_orphan_refuses(tmp_path, case, windowed):
    log = replay(tmp_path, "dependency_reach_" + case, windowed=windowed)
    if case.startswith("orphan"):
        assert "Detached (another tab changed it since that step)" in log, log[-3000:]


@pytest.mark.parametrize("windowed", [False, True])
@pytest.mark.parametrize("case", [
    "new_child", "parent", "private_link", "master_link", "mesh_user", "camera", "active",
    "child_edit", "parent_edit", "mesh_edit", "undone", "redo",
    "redo_active", "redo_edit", "redo_new_child",
])
def test_independent_users_and_edits_protect_the_entire_chain(tmp_path, case, windowed):
    log = replay(tmp_path, "dependency_" + case, windowed=windowed, witness=not case.startswith("redo_"))
    assert "shared with another tab:" in log, log[-3000:]
    if case in {"child_edit", "parent_edit", "mesh_edit", "undone", "redo_edit"}:
        assert "another tab changed it since that step" in log, log[-3000:]
    else:
        assert "another tab uses it now" in log, log[-3000:]


@pytest.mark.parametrize("case", [
    "edit", "mesh_edit", "undone", "older_undone", "older_edit", "link", "master",
    "parent", "late_parent", "mesh_user", "active", "camera", "redo",
])
def test_foreign_work_refuses_without_moving_either_tab(tmp_path, case):
    log = replay(tmp_path, case)
    assert "shared with another tab:" in log, log[-3000:]
    if case == "older_undone":
        assert "another tab has taken back its own change to it" in log, log[-3000:]
    elif case in {"edit", "mesh_edit", "undone"}:
        assert "another tab changed it since that step" in log, log[-3000:]
    else:
        assert "another tab uses it now" in log, log[-3000:]
