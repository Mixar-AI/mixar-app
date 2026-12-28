# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Which 3D View shows the scene tab rail, in Zen and Engine workspaces alike.

The rail lives on the window's main 3D View (the largest View3D) in every
workspace:

- the native region poll picks the largest View3D of the screen, the first of
  equals, so a split layout shows one rail;
- a View3D whose rail region failed its poll answers no hit or QA target;
- no viewport header carries a Scenes toggle any more.

``bpy`` is a MagicMock in this suite: native code is executed from extracted
source against stub DNA types, Python through doubles.
"""
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from mixar.modules.workflow.ui.headers import view3d_header_filter as HEADER

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src/source/blender"
VIEW3D = SOURCE / "editors/space_view3d"
DRAWER = (VIEW3D / "view3d_scenes_drawer.cc").read_text()
DRAWER_HH = (VIEW3D / "view3d_scenes_drawer.hh").read_text()
ED_HEADER = (SOURCE / "editors/include/ED_scenes_drawer.hh").read_text()
AREA = (SOURCE / "editors/screen/area.cc").read_text()
RNA = (SOURCE / "makesrna/intern/rna_screen_mixar_scenes_drawer.hh").read_text()
QA = (VIEW3D / "view3d_scenes_drawer_qa.cc").read_text()
HEADERS = ROOT / "src/scripts/mixar/modules/workflow/ui/headers"
HEADER_SRC = (HEADERS / "view3d_header_filter.py").read_text(encoding="utf-8")
CONTROLS_SRC = (HEADERS / "zen_scene_controls.py").read_text(encoding="utf-8")


def _function(source: str, signature: str) -> str:
    """`signature` through the closing brace at column 0."""
    start = source.index(signature)
    return source[start:source.index("\n}\n", start) + 3]


# --- native host rule ---------------------------------------------------------

_STUBS = r'''
#include <cassert>
#include <vector>
#define SPACE_VIEW3D 1
#define SPACE_OUTLINER 3
#define RGN_TYPE_WINDOW 0
#define RGN_TYPE_NAV_BAR 13
#define RGN_FLAG_POLL_FAILED (1 << 10)
#define VIEW3D_SCENES_DRAWER_REGION_TYPE RGN_TYPE_NAV_BAR
template<typename T> struct ListBaseT {
  std::vector<T *> items;
  struct It {
    typename std::vector<T *>::const_iterator i;
    T &operator*() const { return **i; }
    It &operator++() { ++i; return *this; }
    bool operator!=(const It &other) const { return i != other.i; }
  };
  It begin() const { return {items.begin()}; }
  It end() const { return {items.end()}; }
};
struct vec2s { short x, y; };
struct ScrVert { vec2s vec; };
struct ARegion { int regiontype; int flag; };
struct ScrArea {
  int spacetype;
  ScrVert *v1, *v3;
  ListBaseT<ARegion> regionbase;
};
struct bScreen { ListBaseT<ScrArea> areabase; };
'''

_CASES = r'''
static ScrVert verts[16];
static int vert_count = 0;
static ScrArea area(int spacetype, short x0, short y0, short x1, short y1)
{
  ScrVert *a = &verts[vert_count++];
  ScrVert *b = &verts[vert_count++];
  a->vec = {x0, y0};
  b->vec = {x1, y1};
  return ScrArea{spacetype, a, b, {}};
}

int main()
{
  // Layout: outliner + properties are bigger editors, the 3D View still hosts.
  ScrArea outliner = area(SPACE_OUTLINER, 0, 0, 1900, 1000);
  ScrArea main_view = area(SPACE_VIEW3D, 0, 0, 1400, 900);
  bScreen layout{{{&outliner, &main_view}}};
  assert(rail_area_is_main_view3d(&layout, &main_view));
  assert(!rail_area_is_main_view3d(&layout, &outliner));

  // Animation: the small camera view never gets a second panel.
  ScrArea camera = area(SPACE_VIEW3D, 0, 500, 500, 900);
  ScrArea big = area(SPACE_VIEW3D, 500, 300, 1700, 900);
  bScreen animation{{{&camera, &big}}};
  assert(!rail_area_is_main_view3d(&animation, &camera));
  assert(rail_area_is_main_view3d(&animation, &big));

  // A user who grows the camera view moves the drawer with it.
  camera.v3->vec = {1600, 1000};
  assert(rail_area_is_main_view3d(&animation, &camera));
  assert(!rail_area_is_main_view3d(&animation, &big));

  // Equal halves: the first in screen order, exactly one host.
  ScrArea left = area(SPACE_VIEW3D, 0, 0, 800, 800);
  ScrArea right = area(SPACE_VIEW3D, 800, 0, 1600, 800);
  bScreen split{{{&left, &right}}};
  assert(rail_area_is_main_view3d(&split, &left));
  assert(!rail_area_is_main_view3d(&split, &right));

  // No 3D View, no screen, an area without vertices: no host.
  bScreen empty{{{&outliner}}};
  assert(!rail_area_is_main_view3d(&empty, &outliner));
  assert(!rail_area_is_main_view3d(nullptr, &main_view));
  ScrArea detached{SPACE_VIEW3D, nullptr, nullptr, {}};
  bScreen broken{{{&detached, &main_view}}};
  assert(rail_area_is_main_view3d(&broken, &main_view));
  assert(!rail_area_is_main_view3d(&broken, &detached));

  // Hosting is the drawer region's last poll; a failed one never hosts.
  ARegion window{RGN_TYPE_WINDOW, 0};
  ARegion drawer{VIEW3D_SCENES_DRAWER_REGION_TYPE, 0};
  main_view.regionbase.items = {&window, &drawer};
  assert(view3d_scenes_drawer_area_hosts(&main_view));
  drawer.flag = RGN_FLAG_POLL_FAILED;
  assert(!view3d_scenes_drawer_area_hosts(&main_view));
  outliner.regionbase.items = {&drawer};
  drawer.flag = 0;
  assert(!view3d_scenes_drawer_area_hosts(&outliner));
  assert(!view3d_scenes_drawer_area_hosts(nullptr));
  return 0;
}
'''


def test_native_host_rule_picks_the_window_main_view3d(tmp_path):
    compiler = shutil.which("c++") or shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("A C++ compiler is required for the native host rule")
    rule = _function(DRAWER, "static bool rail_area_is_main_view3d(")
    hosts = _function(ED_HEADER, "inline bool view3d_scenes_drawer_area_hosts(")
    source = tmp_path / "host.cc"
    source.write_text(_STUBS + rule + hosts + _CASES)
    binary = tmp_path / "host"
    built = subprocess.run([compiler, "-std=c++17", str(source), "-o", str(binary)],
                           capture_output=True, text=True)
    assert built.returncode == 0, built.stdout + built.stderr
    executed = subprocess.run([str(binary)], capture_output=True, text=True)
    assert executed.returncode == 0, executed.stdout + executed.stderr


def test_region_poll_is_the_host_rule_in_every_workspace():
    poll = _function(DRAWER, "static bool rail_region_poll(")
    assert "rail_area_is_main_view3d(params->screen, params->area)" in poll
    first_layout = _function(DRAWER, "static bool rail_area_hosts_in_wm(")
    assert "rail_area_is_main_view3d(screen, area)" in first_layout
    for path in VIEW3D.glob("view3d_scenes_*"):
        text = path.read_text(encoding="utf-8")
        assert "Zen Mode" not in text, path.name
        assert "workspace_is_zen" not in text, path.name


def test_a_view3d_that_lost_the_rail_answers_no_hit_or_qa_target():
    contains = _function(ED_HEADER, "inline bool view3d_scenes_drawer_contains_xy(")
    assert "RGN_FLAG_POLL_FAILED" in contains
    provider = _function(QA, "void rail_qa_targets(")
    assert provider.index("RGN_FLAG_POLL_FAILED") < provider.index("regiondata")


def test_python_asks_native_which_area_hosts():
    assert '"mixar_scenes_drawer_hosts"' in RNA
    assert "view3d_scenes_drawer_area_hosts(area)" in RNA


# --- the Engine header --------------------------------------------------------

class _Layout:
    def __init__(self, calls):
        self.calls = calls

    def mixar_surface(self, **kwargs):
        self.calls.append(("surface", kwargs))
        return self

    def row(self, **_kwargs):
        return self


def _draw_header(monkeypatch, *, workspace, area):
    calls = []
    monkeypatch.setattr(HEADER, "_original_header_draw",
                        lambda self, context: calls.append(("stock", None)))
    header = SimpleNamespace(layout=_Layout(calls))
    context = SimpleNamespace(workspace=SimpleNamespace(name=workspace), area=area)
    HEADER._patched_header_draw(header, context)
    return [name for name, _ in calls]


def test_engine_main_viewport_header_has_no_scenes_toggle(monkeypatch):
    """Scenes are the tab rail at the viewport's left edge, so the host
    viewport's header is Blender's stock one too."""
    host = SimpleNamespace(mixar_scenes_drawer_hosts=lambda: True)
    for workspace in ("Layout", "Texturing", "Animation"):
        assert _draw_header(monkeypatch, workspace=workspace, area=host) == ["stock"], workspace
    assert "scenes_drawer_toggle" not in HEADER_SRC
    assert "draw_scenes_button" not in CONTROLS_SRC


def test_other_engine_viewports_keep_the_untouched_stock_header(monkeypatch):
    def broken():
        raise ReferenceError("area freed")

    for area in (SimpleNamespace(mixar_scenes_drawer_hosts=lambda: False),
                 SimpleNamespace(mixar_scenes_drawer_hosts=broken),
                 SimpleNamespace(), None):
        assert _draw_header(monkeypatch, workspace="Layout", area=area) == ["stock"]
