# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise RNA removal and editor replacement with a timerless scrub before playback."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

BLENDER = Path(__file__).resolve().parents[1] / "src/source/blender"


def function(path, signature):
    source = (BLENDER / path).read_text(encoding="utf-8")
    start = source.index(signature)
    return source[start:source.index("\n}", start) + 2]


class SceneRemoval(unittest.TestCase):
    def test_scrub_and_playback(self):
        compiler = shutil.which("c++") or shutil.which("clang++")
        if not compiler:
            self.skipTest("C++ compiler required")
        # Use the real editor timer filter. Only the window system, scene data and
        # the final free are stand-ins. Check references at unlink time.
        program = r"""
#include <cassert>
#include <functional>
#include <vector>
#define BLI_assert assert
#define BKE_reportf(...) assert(false)
template<class T> using FunctionRef = std::function<T>;
struct Scene {} removed, survivor;
struct ScreenAnimData { Scene *scene; } playing{&removed}, unrelated{&survivor};
struct wmTimer { ScreenAnimData *customdata; } timer{&playing}, other{&unrelated};
struct bScreen { wmTimer *animtimer; bool scrubbing; };
struct wmWindow { Scene *scene; bScreen screen; wmWindow *parent = nullptr; };
struct wmWindowManager { std::vector<wmWindow> windows; };
struct WorkSpace { Scene *sequencer_scene; };
struct Main {
  struct { wmWindowManager manager; wmWindowManager *first() { return &manager; } } wm;
  std::vector<WorkSpace> workspaces = {{&removed}};
};
struct bContext { Scene *scene; wmWindowManager *wm; };
struct PointerRNA { Scene *data; };
struct ReportList {};
constexpr int NC_WINDOW = 0;
bool BKE_scene_can_be_removed(Main *, Scene *) { return true; }
Scene *BKE_scene_find_replacement(Main &, Scene &) { return &survivor; }
bScreen *WM_window_get_active_screen(wmWindow *w) { return &w->screen; }
wmWindowManager *CTX_wm_manager(bContext *c) { return c->wm; }
bScreen *ED_screen_animation_playing(wmWindowManager *wm) {
  for (auto &w : wm->windows) if (w.screen.scrubbing || w.screen.animtimer) return &w.screen;
  return nullptr;
}
void ED_screen_animation_play(bContext *, int, int) { assert(false); }
Scene *ED_screen_find_playing_scene(const bScreen *s) { return s->animtimer->customdata->scene; }
void screen_stop_playback(Main *, wmWindowManager *, wmWindow *w, bScreen *s) {
  assert(&w->screen == s && s->animtimer == &timer);
  s->animtimer = nullptr;
}
void WM_jobs_kill_all_from_owner(wmWindowManager *, Scene *) {}
void WM_window_set_active_scene(Main *, bContext *, wmWindow *w, Scene *s) {
  assert(w->scene == &removed && !w->screen.animtimer);
  w->scene = s;
}
void WM_event_add_notifier(bContext *, int, void *) {}
void ED_screen_scene_change(bContext *, wmWindow *w, Scene *s, bool) { w->scene = s; }
Scene *CTX_data_scene(bContext *c) { return c->scene; }
void CTX_data_scene_set(bContext *c, Scene *s) { c->scene = s; }
void rna_Main_ID_remove(Main *m, ReportList *, PointerRNA *id, bool unlink, bool, bool) {
  assert(unlink && id->data == &removed);
  for (auto &w : m->wm.first()->windows) assert(w.scene == &survivor);
  assert(m->workspaces.front().sequencer_scene == &survivor);
  id->data = nullptr;
}
"""
        program += function("editors/screen/screen_edit.cc", "void ED_screen_animation_stop(")
        program += "\n" + function("editors/scene/scene_edit.cc", "bool ED_scene_replace_active_for_deletion(")
        program += "\n" + function("makesrna/intern/rna_main_api.cc", "static void rna_Main_scenes_remove(")
        program += r"""
int main() {
  for (int count : {1, 2}) {
    Main m;
    auto &windows = m.wm.first()->windows;
    windows.push_back({&removed, {nullptr, true}});
    if (count == 2) windows.push_back({&removed, {&timer, false}});
    windows.push_back({&survivor, {count == 1 ? &other : nullptr, false}});
    PointerRNA id{&removed};
    bContext c{&removed, m.wm.first()};
    rna_Main_scenes_remove(&m, &c, nullptr, &id, true);
    assert(!id.data && c.scene == &survivor);
    assert(windows.front().screen.scrubbing);
    if (count == 1) assert(windows.back().screen.animtimer == &other);
  }
}
"""
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "remove.exe"
            subprocess.run([compiler, "-std=c++17", "-x", "c++", "-", "-o", binary],
                           input=program, text=True, check=True)
            subprocess.run([binary], check=True)
