# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

import os
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src/source/blender"


def test_cpu_packed_corner_equivalence_and_glass_damage(tmp_path):
    compiler = shutil.which("cl") or shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("No standalone C++ compiler")
    binary = tmp_path / "small.exe"
    source = ROOT / "tests/native/viewport_small_work.cc"
    if Path(compiler).stem.lower() == 'cl':
        args = ["/nologo", "/EHsc", "/std:c++17", f"/I{SOURCE}", str(source), f"/Fe:{binary}"]
    else:
        args = ["-std=c++17", "-I", str(SOURCE), str(source), "-o", str(binary)]
    subprocess.run([compiler, *args], cwd=tmp_path, check=True)
    env = os.environ.copy()
    key = "MIXAR_TEST_MESH_CORNER_CUTOFF"
    env.pop(key, None)
    subprocess.run([str(binary)], cwd=tmp_path, env=env, check=True)
    for value in ("0", "24", "2048", "65536", "65537", "24x", "-1", "", "99999999999"):
        expected = value if value in ("0", "24", "2048", "65536") else "1024"
        subprocess.run([str(binary), expected], cwd=tmp_path, env={**env, key: value}, check=True)


def test_dispatch_guards_and_join_before_publication():
    path = SOURCE / 'draw/intern'
    for name in ('pos', 'lnor', 'vnor', 'orco', 'weights', 'attributes'):
        source = (path / f'mesh_extractors/extract_mesh_vbo_{name}.cc').read_text()
        assert source.index('mixar_small_mesh(mr)') < source.index('to_corner_gpu(mr')
        assert 'MeshExtractType::Mesh' in source
    context = (path / 'draw_context.cc').read_text()
    worker = context.split('threading::parallel_for(pending.index_range()', 1)[1].split('});', 1)[0]
    for name in ('bounds_min_max', 'loose_edges', 'loose_verts', 'corner_tris', 'face_normals', 'vert_normals'):
        assert f'mesh.{name}()' in worker
    for forbidden in ('item.object', 'GPU_', 'BKE_main', 'drw_engines_cache_populate'):
        assert forbidden not in worker
    assert 'if (prewarm && !ref.is_dupli()' in context and 'DEG_is_evaluated(mesh)' in context


def test_surviving_pill_never_runs_close_or_show(monkeypatch):
    from mixar.modules.agent_bubble.core import bubble_lifecycle as bl

    class WM(dict):
        windows = [NS(screen=NS(areas=[NS(type='AGENT_BUBBLE')]))]

    fake = MagicMock()
    fake.context.window_manager = WM()
    fake.app.timers.is_registered.return_value = False
    monkeypatch.setattr(bl, 'bpy', fake)
    monkeypatch.setattr(bl.pill_icons, 'refresh', lambda: None)
    monkeypatch.setattr(bl, 'sign_in_holds_autoshow', lambda: False)
    monkeypatch.setattr(bl._st, 'window_unavailable', False)
    monkeypatch.setattr(bl._st, 'load_autoshow_attempts', 0)
    bl.reset_restored_bubbles_after_load()
    assert bl._load_autoshow_tick_inner() is None
    assert not fake.ops.mock_calls and not fake.app.timers.register.called


def test_window_request_uses_uid_and_honors_os_refusal(monkeypatch):
    from mixar.modules.agent_bubble.core import bubble_autoshow as ba, bubble_lifecycle as bl
    wm = {}
    window = NS(screen=NS(session_uid=133))
    monkeypatch.setattr(ba, 'find_target_context', lambda: (window, None, None))
    monkeypatch.setattr(bl, 'bpy', NS(context=NS(window_manager=wm)))
    monkeypatch.setattr(bl._st, 'window_unavailable', False)
    assert bl._request_native_pill()
    assert list(wm.values()) == [133]
    wm[bl._LOAD_REQUEST] = -1
    assert bl._request_native_pill()
    assert bl._st.window_unavailable
    handler = (SOURCE / 'windowmanager/intern/wm_window.cc').read_text()
    guard = handler.index('if (BubbleOpenScope::depth')
    assert guard < handler.index('wm_event_do_notifiers(C)', guard)


def test_progress_writes_only_the_changed_scalar():
    from mixar.modules.common.job_queue.ui.properties.queue_properties import _patch_row

    class Row(dict):
        bl_rna = object()
        state = 'RUNNING_POLL'
        label = 'vehicle'
        substate_text = '75%'

    row = Row()
    fields = NS(state=row.state, label=row.label, substate_text=row.substate_text)
    for _ in range(100):
        _patch_row(row, fields)
    assert not row
    fields.substate_text = '80%'
    _patch_row(row, fields)
    assert row == {'substate_text': '80%'}
