# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dispatch the Win32 tracking code with a reentrant child move on a Linux builder."""

from pathlib import Path
import shutil
import subprocess

import pytest


SOURCE = Path(__file__).resolve().parents[1] / "src/intern/ghost/intern/GHOST_SystemWin32.cc"


def test_reentrant_move_and_tracking_lifetime(tmp_path):
    compiler = shutil.which("g++")
    if not compiler:
        pytest.skip("requires a C++ compiler")
    source = SOURCE.read_text()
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
    test = tmp_path / "tracking.cc"
    test.write_text(fixture + declarations + move + callbacks + lifecycle)
    binary = tmp_path / "tracking"
    subprocess.run([compiler, "-std=c++17", "-D_GLIBCXX_DEBUG", str(test), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], cwd=tmp_path, check=True)
