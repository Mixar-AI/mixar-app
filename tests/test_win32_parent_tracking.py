# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise Win32 tracking with stubbed native windows on any builder."""

from pathlib import Path
import shutil
import subprocess

import pytest


SOURCE = Path(__file__).resolve().parents[1] / "src/intern/ghost/intern/GHOST_SystemWin32.cc"


def _run_cpp(tmp_path, program):
    compiler = shutil.which("cl") or shutil.which("g++") or shutil.which("clang++")
    if not compiler:
        pytest.skip("requires a C++ compiler")
    test = tmp_path / "tracking.cc"
    test.write_text(program, encoding="utf-8")
    binary = tmp_path / "tracking.exe"
    if Path(compiler).stem.lower() == "cl":
        args = ["/nologo", "/EHsc", "/utf-8", "/std:c++17", str(test), f"/Fe:{binary}"]
    else:
        args = ["-std=c++17", "-D_GLIBCXX_DEBUG", str(test), "-o", str(binary)]
    subprocess.run([compiler, *args], cwd=tmp_path, check=True)
    subprocess.run([str(binary)], cwd=tmp_path, check=True)


def test_reentrant_move_and_tracking_lifetime(tmp_path):
    source = SOURCE.read_text(encoding="utf-8")
    declarations = source[source.index("enum MixarTrackMode"):source.index("static void mixar_reposition_child(")]
    callbacks = source[source.index("static void mixar_reposition_children_for_parent("):
                       source.index("/* ---- chromeless window subclass")]
    fixture = r"""
#include <cassert>
#include <cstdint>
#include <unordered_map>
#include <unordered_set>
#include <vector>
using HWND = void *;
using UINT = unsigned int;
using WPARAM = uintptr_t;
using LPARAM = intptr_t;
using LRESULT = intptr_t;
using UINT_PTR = uintptr_t;
using DWORD_PTR = uintptr_t;
#define CALLBACK
enum { WM_APP=0x8000, WM_WINDOWPOSCHANGED=0x47, WM_NCDESTROY=0x82, SWP_NOSIZE=1, SWP_NOMOVE=2 };
struct WINDOWPOS { UINT flags; };
static std::unordered_set<HWND> hooked;
static int posted = 0, moved = 0;
static bool close_during_move = true;
bool IsWindow(HWND h) { return h != nullptr; }
bool PostMessage(HWND, UINT, WPARAM, LPARAM) { ++posted; return true; }
template<typename Proc> bool SetWindowSubclass(HWND h, Proc, UINT_PTR, DWORD_PTR) { hooked.insert(h); return true; }
template<typename Proc> bool RemoveWindowSubclass(HWND h, Proc, UINT_PTR) { return hooked.erase(h); }
LRESULT DefSubclassProc(HWND, UINT, WPARAM, LPARAM) { return 0; }
static void mixar_remove_parent_hook(HWND);
"""
    move = r"""
static void mixar_reposition_child(MixarParentTrackInfo &info)
{
  ++moved;
  if (close_during_move) {
    mixar_remove_parent_hook(info.child);
  }
}
"""
    lifecycle = r"""
int main()
{
  int windows[4];
  HWND host = &windows[0], other = &windows[1], child = &windows[2], sibling = &windows[3];
  auto track = [](HWND c, HWND p) {
    mixar_install_parent_hook(c, p, MIXAR_TRACK_RELATIVE_OFFSET, 0, 0, 0);
  };
  auto send = [](HWND p, UINT msg) {
    WINDOWPOS wp{0};
    mixar_parent_track_subclass_proc(p, msg, 0, reinterpret_cast<LPARAM>(&wp), 2, 0);
  };
  track(child, host);
  track(sibling, host);
  send(host, WM_WINDOWPOSCHANGED);
  send(host, WM_WINDOWPOSCHANGED);
  assert(posted == 1);
  send(host, MIXAR_WM_PARENT_TRACK_REPOSITION);
  assert(moved == 2 && hooked.empty());

  close_during_move = false;
  track(child, host);
  send(host, WM_WINDOWPOSCHANGED);
  track(child, other);
  assert(!hooked.count(host));
  track(sibling, host);
  send(host, MIXAR_WM_PARENT_TRACK_REPOSITION); // queued before the reparent
  assert(moved == 2);
  send(host, WM_WINDOWPOSCHANGED);
  send(host, MIXAR_WM_PARENT_TRACK_REPOSITION);
  assert(moved == 3);
  send(other, WM_NCDESTROY);
  assert(!s_parent_tracks.count(child) && hooked.count(host));
  mixar_remove_parent_hook(sibling);
  assert(s_parent_tracks.empty() && s_parent_track_pending.empty() && hooked.empty());
}
"""
    _run_cpp(tmp_path, fixture + declarations + move + callbacks + lifecycle)


def test_island_growth_and_status_pill_keep_their_offsets(tmp_path):
    source = SOURCE.read_text(encoding="utf-8")

    def function(signature):
        start = source.index(signature)
        return source[start:source.index("\n}", start) + 2]

    subclass = function("static LRESULT CALLBACK mixar_min_size_subclass_proc(")
    assert "mixar_track_child_move(hwnd," in subclass.split("uMsg == WM_WINDOWPOSCHANGED")[1]
    tracking = source[source.index("enum MixarTrackMode"):source.index(
        "static void mixar_reposition_children_for_parent(")]
    fixture = r"""
#include <cassert>
#include <cstddef>
#include <unordered_map>
#include <unordered_set>
struct RECT { int left, top, right, bottom; };
using HWND = RECT *;
using UINT = unsigned int;
struct WINDOWPOS { int x, y; UINT flags; };
enum { WM_APP=0x8000, SWP_NOSIZE=1, SWP_NOMOVE=2, SWP_NOZORDER=4,
       SWP_NOACTIVATE=16, SWP_NOOWNERZORDER=512 };
static std::unordered_set<HWND> s_drag_states;
static HWND iconic = nullptr;
static float scale;
bool IsIconic(HWND hwnd) { return hwnd == iconic; }
bool GetWindowRect(HWND hwnd, RECT *r) { *r = *hwnd; return true; }
HWND mixar_get_hwnd(void *p) { return static_cast<HWND>(p); }
float mixar_get_dpi_scale_from_ghost(void *) { return scale; }
void SetWindowPos(HWND h, HWND, int x, int y, int, int, UINT flags)
{
  assert(flags & SWP_NOSIZE);
  *h = {x, y, x + h->right - h->left, y + h->bottom - h->top};
}
"""
    program = r"""
int main()
{
  RECT host{100, 50, 1800, 1200}, island{300, 900, 978, 1130}, pill{0, 0, 100, 40};
  auto &seat = s_parent_tracks[&island];
  seat = {&island, &host, MIXAR_TRACK_RELATIVE_OFFSET, 200, 850, 0};
  auto &status = s_parent_tracks[&pill];
  status = {&pill, &island, MIXAR_TRACK_ABOVE_TOP_LEFT, 0, 6, 0};

  // Grow upward for Rules, then drag the host. Keep the island bottom margin.
  island.top -= 177;
  WINDOWPOS pos{island.left, island.top, 0};
  mixar_track_child_move(&island, &pos);
  host = {110, 60, 1810, 1210};
  mixar_reposition_child(seat);
  assert(island.left == 310 && island.bottom == 1140);

  // A resize without a move, a minimized host and an unfinished drag
  // must not replace the last settled position with temporary coordinates.
  pos = {0, 0, SWP_NOMOVE};
  mixar_track_child_move(&island, &pos);
  iconic = &host;
  pos = {-32000, -32000, 0};
  mixar_track_child_move(&island, &pos);
  iconic = nullptr;
  s_drag_states.insert(&island);
  pos = {340, 520, SWP_NOSIZE};
  mixar_track_child_move(&island, &pos);
  assert(seat.offset_x == 200 && seat.offset_y == 673);
  SetWindowPos(&island, nullptr, pos.x, pos.y, 0, 0, pos.flags);
  Mixar_WindowEndDrag(&island);
  assert(seat.offset_x == 230 && seat.offset_y == 460);

  for (float dpi : {1.0f, 1.25f, 1.5f, 2.0f}) {
    scale = dpi;
    for (int margin : {-10, 0}) {
      Mixar_WindowPositionAboveParent(&pill, &island, margin, 6);
      island.left += 5;
      island.top -= 10;
      mixar_reposition_child(status);
      assert(pill.left - island.left == int(margin * dpi));
      assert(island.top - pill.bottom == int(6 * dpi));
    }
  }
}
"""
    _run_cpp(tmp_path, fixture + tracking + function("static void mixar_track_child_move(")
             + function('extern "C" void Mixar_WindowPositionAboveParent(')
             + function('extern "C" void Mixar_WindowEndDrag(') + program)


def test_rules_and_history_borrow_height_only_until_they_close(tmp_path):
    include = SOURCE.parents[3] / "source/blender/editors/space_agent_bubble/agent_bubble_size.hh"
    _run_cpp(tmp_path, f'#include "{include.as_posix()}"\n' + r"""
#include <cassert>
int main()
{
  blender::AgentBubbleOverlaySize size;
  auto open = [&](int height) { return size.request(false, true, height, 407); };
  auto close = [&](int height, int floor = 230) {
    return size.request(false, false, height, floor);
  };
  assert(size.apply(open(230), 230) == 407);
  assert(size.apply(close(407), 407) == 230);
  assert(size.apply(open(271), 271) == 407);
  assert(size.apply(close(407, 290), 407) == 290);
  // A user resize between layout and delivery of the resize notifier wins.
  assert(size.apply(open(254), 254) == 407);
  assert(size.apply(close(407), 540) == 540);
  assert(open(500) == 0 && close(500) == 0);
  // A quick reopen cancels the queued shrink without losing the original size.
  assert(size.apply(open(249), 249) == 407);
  assert(close(407) == 249 && open(407) == 0);
  assert(size.apply(close(407), 407) == 249);
  // A conversation supersedes the temporary growth.
  assert(size.apply(open(240), 240) == 407);
  assert(size.request(true, true, 407, 407) == 0 && close(407) == 0);
  assert(size.apply(size.request(true, false, 230, 407), 230) == 407);
  // On a short host the fitted size can be less than the default.
  assert(size.apply(size.request(false, true, 230, 358), 230) == 358);
  assert(size.apply(close(358), 358) == 230);
}
""")
