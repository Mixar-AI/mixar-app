# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""All saves share native window isolation. Only restored windows need a purge."""

from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

from mixar.modules.agent_bubble.core import bubble_lifecycle as lifecycle


def test_save_never_installs_a_python_purge():
    bootstrap = Path(__file__).parents[1] / "src/scripts/mixar/bootstrap/agent_bubble_module.py"
    assert "handlers.save_" not in bootstrap.read_text()
    assert not hasattr(lifecycle, "on_save_pre")
    with pytest.raises(RuntimeError):
        with lifecycle.keep_windows_for_snapshot(), lifecycle.keep_windows_for_snapshot():
            raise RuntimeError("disk full")
    assert not hasattr(lifecycle._st, "snapshot_save_depth")


def test_load_only_purges_when_a_real_bubble_survived(monkeypatch):
    host = NS(screen=NS(areas=[NS(type='VIEW_3D')]))
    windows = [host, NS(screen=None)]
    purge = MagicMock(side_effect=lambda: (windows.pop(), {'FINISHED'})[1])
    wm = NS(windows=windows)
    monkeypatch.setattr(lifecycle, 'bpy', NS(context=NS(window_manager=wm),
                        ops=NS(mixar=NS(agent_bubble_purge_windows=purge))))
    assert lifecycle.close_restored_agent_bubble_windows() == 0
    purge.assert_not_called()
    windows.append(NS(screen=NS(areas=[NS(type='AGENT_BUBBLE')])))
    assert lifecycle.close_restored_agent_bubble_windows() == 1
    purge.assert_called_once_with()
    assert windows[0] is host


def test_native_writer_excludes_orphans_and_restores_window_order():
    native = (Path(__file__).parents[1] / "src" / "source/blender/windowmanager/intern/wm_files.cc").read_text()
    assert "screen.areabase.first()->spacetype == SPACE_AGENT_BUBBLE" in native
    assert "removed_layouts.contains(rel.value)" in native
    assert "rel.parentid == link.window->winid" in native
    for what in ("screens", "windows", "relations", "layouts"):
        assert f"stash.{what}.rbegin()" in native
    assert "BLI_insertlinkafter(&wm->windows, it->prev, it->window)" in native
    assert "wm_agent_bubble_windows_unlink_for_write(G_MAIN, wm)" in native
