# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the native local view lookup with deterministic window ownership."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class LocalViewTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("c++"), "requires C++ compiler")
    def test_viewport_context(self):
        path = Path(__file__).resolve().parents[1] / "src/source/blender/makesrna/intern/rna_object_api.cc"
        source = path.read_text()
        helper = source[source.index("static Base *rna_Object_local_view_property_helper"):
                        source.index("static bool rna_Object_local_view_get")]
        code = """
#include <cassert>
struct bScreen {} screen, inactive;
struct SpaceLink {};
struct View3D { bool *localvd; };
struct Scene {} scene;
struct ViewLayer { char name[8]; } layer;
struct Object { struct { char name[8]; } id; };
struct Base {} base;
struct ReportList { int errors; };
enum { RPT_ERROR, RPT_WARNING };
void BKE_report(ReportList *r, int, const char *) { ++r->errors; }
void BKE_reportf(ReportList *, int, const char *, ...) {}
struct wmWindow {} window;
struct wmWindowManager {} manager;
struct Main {
  struct { wmWindowManager *first() { return &manager; } } wm;
} main_data, *G_MAIN = &main_data;
bool local = true;
View3D viewport{&local}, unrelated{&local};
wmWindow *ED_screen_window_find(bScreen *s, wmWindowManager *) {
  return s == &screen ? &window : nullptr;
}
bool ED_screen_area_find_with_spacedata(bScreen *, SpaceLink *s, bool) {
  return s == reinterpret_cast<SpaceLink *>(&viewport);
}
Scene *WM_window_get_active_scene(wmWindow *w) { assert(w); return &scene; }
ViewLayer *active = &layer;
ViewLayer *WM_window_get_active_view_layer(wmWindow *w) { assert(w); return active; }
int syncs = 0;
void BKE_view_layer_synced_ensure(Main &, Scene *s, ViewLayer *v) {
  assert(s == &scene && v == &layer);
  ++syncs;
}
Base *BKE_view_layer_base_find(ViewLayer *, Object *) { return &base; }
""" + helper + """
int main() {
  Scene *out = nullptr;
  ReportList reports{};
  Object ob{};
  auto lookup = [&](bScreen *s, View3D *v) {
    return rna_Object_local_view_property_helper(s, v, &ob, &reports, &out);
  };
  assert(!lookup(&inactive, &viewport));
  assert(!lookup(&screen, &unrelated));
  active = nullptr;
  assert(!lookup(&screen, &viewport));
  assert(!out && reports.errors == 3 && !syncs);
  active = &layer;
  assert(lookup(&screen, &viewport) == &base && out == &scene && syncs == 1);
}
"""
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "lookup.exe"
            subprocess.run(["c++", "-std=c++17", "-x", "c++", "-", "-o", binary],
                           input=code, text=True, check=True)
            subprocess.run([binary], check=True)


if __name__ == "__main__":
    unittest.main()
