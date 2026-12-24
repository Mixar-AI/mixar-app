# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""A tab's discarded redo branch keeps no sculpt step (mixar-backend#2319).

Per-tab undo keeps the steps of a redo branch a push ends as skip steps. A
sculpt step left there kept its BMLog entry linked after the log's current
entry: stroke, stroke, undo, stroke, undo, undo un-applied the discarded
stroke twice and crashed in bmesh_radial_loop_remove. The production function
that frees them is compiled against a minimal undo stack and run."""
from pathlib import Path
import os
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'src/source/blender/blenkernel/intern/undo_system.cc'
FIXTURE = ROOT / 'tests/native/undo_tab_redo_branch_free_sculpt.cc'
SIGNATURE = 'static void undosys_tab_redo_branch_free_sculpt('
CALL = 'undosys_tab_redo_branch_free_sculpt(ustack, '


def body(source, signature):
    start = source.index(signature)
    return source[start:source.index('\n}', start) + 2]


@pytest.fixture(scope='module')
def binary(tmp_path_factory):
    compiler = (shutil.which('cl') if os.name == 'nt' else None)
    compiler = compiler or shutil.which('clang++') or shutil.which('g++')
    if not compiler:
        pytest.skip('C++ compiler required')
    folder = tmp_path_factory.mktemp('undo-redo-branch')
    cpp = folder / 'branch.cc'
    cpp.write_text(FIXTURE.read_text().replace('// PRODUCTION_FUNCTION', body(SOURCE.read_text(), SIGNATURE)))
    out = folder / ('branch.exe' if os.name == 'nt' else 'branch')
    if Path(compiler).stem.lower() == 'cl':
        cmd = [compiler, '/nologo', '/EHsc', '/std:c++17', str(cpp), '/Fe:' + str(out)]
    else:
        cmd = [compiler, '-std=c++17', str(cpp), '-o', str(out)]
    proc = subprocess.run(cmd, cwd=folder, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return out


@pytest.mark.parametrize('case', ['stroke_after_undo', 'newest_first', 'other_tabs_stay', 'at_top',
                                 'active_not_left_on_skip', 'document'])
def test_redo_branch_sculpt_steps_are_freed(binary, case):
    proc = subprocess.run([str(binary), case], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_freed_before_a_stroke_adds_its_log_entry_and_at_every_push():
    source = SOURCE.read_text()
    init = body(source, 'UndoStep *BKE_undosys_step_push_init_with_type(')
    # Before the step exists: the stroke's BMLog entry is appended while it accumulates.
    assert CALL + 'BKE_undo_tab_uid_for_push(C));' in init
    assert init.index(CALL) < init.index('ut->step_encode_init(C, us);')
    push = body(source, 'eUndoPushReturn BKE_undosys_step_push_with_type(')
    # A push of another type (a memfile step in Sculpt Mode) has no initialized step.
    assert CALL + 'us->mixar_tab_uid);' in push
    # Before the branch's other steps lose the tag the walk finds them by.
    assert push.index(CALL) < push.index('it->mixar_tab_uid = UNDO_TAB_DOCUMENT;')
