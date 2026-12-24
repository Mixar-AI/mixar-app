# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Check the private screen path against the normal layout removal contract."""

from pathlib import Path
import shutil
import subprocess

import pytest


def test_only_private_bubble_screens_skip_graph_rebuild(tmp_path):
    compiler = shutil.which("cl") or shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("No standalone C++ compiler")
    root = Path(__file__).resolve().parents[1]
    code = (root / 'src/source/blender/windowmanager/intern/wm_window.cc').read_text()
    close = code.split('void wm_window_close(bContext *C,', 1)[1]
    start = close.index('    if (was_agent_bubble_win && is_single_editor')
    end = close.index('    WM_event_add_notifier(C, NC_SCREEN | ND_LAYOUTDELETE', start)
    assert close.index('wm_window_free(C, wm, win);') < start
    snippet = close[start:end]
    source = tmp_path / 'close.cc'
    source.write_text('''
#include <cassert>
constexpr int SPACE_AGENT_BUBBLE = 1, LIB_ID_FREE_NO_MAIN = 1;
struct ID { void *lib, *override_library, *properties; int users; };
struct Area { int spacetype, spacedata; };
struct Areas { Area area; Area *first() { return &area; } };
struct Screen { ID id; Areas areabase; };
struct Layout { Screen *screen; };
struct Main { bool is_memfile_undo_written; };
bool BLI_listbase_is_single(int *n) { return *n == 1; }
void id_us_min(ID *id) { --id->users; }
int rebuilds, freed, layouts, detached;
void BKE_libblock_management_main_remove(Main *main, Screen *) {
  main->is_memfile_undo_written = false;
  ++detached;
}
void BKE_id_free_ex(Main *main, Screen *s, int flags, bool from_tags) {
  assert(!main && flags == LIB_ID_FREE_NO_MAIN && !from_tags && s->id.users == 0);
  ++freed;
}
void BKE_workspace_layout_remove(Main *, int, Layout *l) {
  if (l->screen) {
    ++rebuilds; // BKE_id_free -> BKE_libblock_relink_multiple with a live Main
    id_us_min(&l->screen->id);
    ++freed;
  }
  ++layouts;
}
void close_layout(Main *bmain, Layout *layout, bool was_agent_bubble_win, bool is_single_editor) {
  Screen *screen = layout->screen;
  int workspace = 0;
''' + snippet + '''
}
int main() {
  for (int i = 0; i < 9; ++i) {
    Main main{bool(i % 2)};
    Screen s{};
    s.id.users = 1;
    s.areabase.area = {i == 2 ? 0 : SPACE_AGENT_BUBBLE, i == 3 ? 2 : 1};
    if (i == 4) s.id.lib = &main;
    if (i == 5) s.id.override_library = &main;
    if (i == 6) s.id.properties = &main;
    Layout layout{&s};
    close_layout(&main, &layout, i != 7, i != 8);
    assert(s.id.users == 0 && main.is_memfile_undo_written == bool(i % 2));
    assert(layouts == i + 1 && freed == layouts);
    assert(rebuilds == (i < 2 ? 0 : i - 1));
  }
  assert(detached == 2);
}
''')
    binary = tmp_path / "close.exe"
    if Path(compiler).stem.lower() == "cl":
        args = ["/nologo", "/EHsc", "/std:c++17", str(source), f"/Fe:{binary}"]
    else:
        args = ["-std=c++17", str(source), "-o", str(binary)]
    subprocess.run([compiler, *args], cwd=tmp_path, check=True)
    subprocess.run([str(binary)], cwd=tmp_path, check=True)
