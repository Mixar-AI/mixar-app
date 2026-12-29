# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Undo and redo around Edit Mode operators that add a datablock (Separate)."""

from __future__ import annotations

import json
import os
import subprocess

import pytest

from test_undo_isolation import BINARY, HERE

SCRIPT = HERE / "undo_lab_separate.py"
pytestmark = pytest.mark.skipif(BINARY is None, reason="no Mixar bundle (set MIXAR_APP or build build/Dev)")


@pytest.fixture(scope="module")
def seen(tmp_path_factory):
    env = dict(os.environ, MIXAR_PER_TAB_UNDO="1",
               MIXAR_UNDO_LAB_OUT=str(tmp_path_factory.mktemp("separate")))
    proc = subprocess.run([str(BINARY), "--background", "--factory-startup", "--python", str(SCRIPT)],
                          env=env, capture_output=True, text=True, timeout=300)
    line = next((l for l in proc.stdout.splitlines() if l.startswith("SEPU ")), None)
    assert line, f"no result; rc={proc.returncode}\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}"
    return json.loads(line[5:])


def wrong(seen, *words):
    picked = {name: got for name, got in seen.items() if all(word in name for word in words)}
    assert picked, (words, list(seen))
    return {name: got for name, got in picked.items() if got is not True}


def test_one_undo_of_separate_leaves_no_doubled_face(seen):
    assert not wrong(seen, "doubled")


def test_undo_to_object_mode_and_redo_loses_no_face(seen):
    assert not wrong(seen, "loses no face")


def test_another_tabs_step_between_is_left_alone(seen):
    assert not wrong(seen, "other tab")


def test_every_walk_around_an_edit_mode_datablock_change(seen):
    assert not wrong(seen)
