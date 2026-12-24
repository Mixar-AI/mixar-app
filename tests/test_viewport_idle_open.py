# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
B = ROOT / 'src/source/blender'
WM = B / 'windowmanager/intern'


@pytest.mark.parametrize('name', ['glass_idle', 'glass_win32', 'zstd_batch'])
def test_native_work(tmp_path, name):
    compiler = shutil.which('clang++') or shutil.which('g++')
    if not compiler:
        pytest.skip('requires a C++ compiler')
    binary = tmp_path / (name + '.exe')
    source = 'glass_idle' if name == 'glass_win32' else name
    args = [compiler, '-std=c++17', '-pthread', '-I', str(B / 'windowmanager'),
            str(ROOT / f'tests/native/{source}.cc'), '-o', str(binary)]
    if name == 'glass_win32':
        args.append('-DTEST_GLASS_WIN32')
    if name == 'zstd_batch':
        for stub in ('BLI_fileops.hh', 'BLI_filereader.hh', 'BLI_task.hh', 'MEM_guardedalloc.h'):
            (tmp_path / stub).write_text('')
        (tmp_path / 'BLI_time.hh').write_text(
            'namespace blender { inline double BLI_time_now_seconds() {'
            'static thread_local double tick = 0; return ++tick; } }')
        args += ['-I', str(tmp_path), '-I', str(B / 'blenlib'), '-I', str(B / 'blenlib/intern')]
        for prefix in ('/opt/homebrew', '/usr/local', '/usr'):
            if Path(prefix, 'include/zstd.h').exists():
                args += ['-I', prefix + '/include', '-L', prefix + '/lib', '-lzstd']
                break
        else:
            pytest.skip('requires Zstandard development headers')
    subprocess.run(args, check=True, cwd=tmp_path)
    subprocess.run([binary], check=True, cwd=tmp_path)


def test_native_queries_are_event_driven():
    glass = (WM / 'wm_draw_mixar_glass.cc').read_text()
    assert glass.count('client_bounds(') == glass.count('is_visible(') == 1
    assert 'wm_glass_placement_changed();' in glass.split('void wm_draw_mixar_glass_free(')[1]
    windows = (WM / 'wm_window.cc').read_text()
    for event in ('WindowMove', 'WindowDPIHintChanged', 'WindowUpdateDecor', 'WindowActivate'):
        assert 'wm_glass_placement_changed();' in windows.split(
            f'case GHOST_kEvent{event}:')[1].split('break;')[0]
    pump = windows.split('static void mixar_pump_native_window_drags(')[1].split('\n}')[0]
    assert pump.index('!mixar_drag_owner') < pump.index('for (wmWindow')
    draw = (WM / 'wm_draw.cc').read_text().split('void wm_draw_update(bContext *C)')[1]
    assert draw.index('wm_draw_update_test_window') < draw.index('Mixar_window_draw_skipped')


def test_reused_screens_renew_their_uid():
    loader = (B / 'blenkernel/intern/blendfile.cc').read_text()
    assert 'BKE_lib_libblock_session_uid_renew(reused_id_iter)' in loader
    replay = (ROOT / 'tests/qa/file_read_window_lifetime_e2e.py').read_text()
    assert '(w.as_pointer(), w.screen.as_pointer())' in replay


def test_open_phases_are_wired_without_per_object_stall_records():
    monitor = (WM / 'wm_stall_monitor.cc').read_text()
    assert 'open_ms' in monitor
    assert 'mixar_open::Sync' in monitor and 'mixar_open::ExtractWait' in monitor
    events = (WM / 'wm_event_system.cc').read_text()
    assert events.index('wm_surfaces_do_depsgraph(C)') < events.index('pending_view = true')
    assert 'mixar_open::FirstView' in (B / 'editors/space_view3d/view3d_draw.cc').read_text()
    loader = (B / 'blenloader/intern/readfile.cc').read_text()
    assert loader.index('blocks_timer.finish()') < loader.index('version_timer(')
    assert loader.index('link_timer.finish()') < loader.index('postlink_timer(')
    for kind in ('vertex', 'index'):
        gl = (B / f'gpu/opengl/gl_{kind}_buffer.cc').read_text()
        assert 'mixar_open::GLUpload, mixar_open::profile.in_view' in gl
        assert 'Mixar_StallScope' not in gl


def test_dock_visibility_and_native_owner_changes_invalidate_placement():
    modal = (WM / 'wm_mixar_modal_dialog.cc').read_text()
    for call in ('SuppressForModal', 'RestoreAfterModal'):
        assert f'Mixar_FloatingDocks{call}();\n  wm_glass_placement_changed();' in modal
    ghost = (ROOT / 'src/intern/ghost/intern/GHOST_SystemWin32.cc').read_text()
    assert 'msg == WM_SHOWWINDOW' in ghost and 'msg == WM_WINDOWPOSCHANGED' in ghost
    # Owner detachment in the window destructor is followed by WM_NCDESTROY
    # after GWLP_USERDATA is cleared. The early message hook must still run.
    proc = ghost.split('LRESULT WINAPI GHOST_SystemWin32::s_wndProc(')[1]
    assert proc.index('msg == WM_NCDESTROY') < proc.index('GWLP_USERDATA')
    calls = ghost.split('SetWindowLongPtr(child, GWLP_HWNDPARENT,')[1:]
    assert calls and all('mixar_placement_dirty.store' in call.splitlines()[1] for call in calls)
