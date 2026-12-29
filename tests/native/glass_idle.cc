/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "wm_glass_crop.hh"
#include "wm_glass_schedule.hh"
#include <cassert>
#include <map>
#include <vector>

using namespace blender;
using GPUContext = int;
struct GHOST_Rect {
  int l_ = 0, t_ = 0, r_ = 0, b_ = 0;
  int getWidth() const
  {
    return r_ - l_;
  }
  int getHeight() const
  {
    return b_ - t_;
  }
};
struct int2 {
  int x = 0, y = 0;
  bool operator!=(const int2 &other) const
  {
    return x != other.x || y != other.y;
  }
};
struct wmWindow {
  GPUContext id;
  GHOST_Rect rect;
  bool shown = true, do_draw = false;
};
struct wmWindowManager {
  std::vector<wmWindow> windows;
};
struct HostBackdrop {
  GlassCrop requested, crop;
  GHOST_Rect bounds;
  bool measured = false, visible = false, ready = false, dirty = false;
  int2 extent;
};
struct Placement {
  GPUContext *host;
  GHOST_Rect offset;
};
struct Mixar_StallScope {
  Mixar_StallScope(const char *, const char *) {}
};
std::map<GPUContext *, HostBackdrop> host_backdrops;
std::map<GPUContext *, Placement> consumer_bounds;
GlassSchedule placement_schedule;
double now = 0;
int queries = 0, scans = 0;
double BLI_time_now_seconds()
{
  return now;
}
GPUContext *window_context(wmWindow *w)
{
  return w ? &w->id : nullptr;
}
wmWindow *host_window(wmWindowManager *wm, wmWindow *)
{
  return &wm->windows.front();
}
wmWindow *WM_window_get_active_screen(wmWindow *w)
{
  return w;
}
bool is_glass_window(wmWindow *w)
{
  ++scans;
  return w->id != 0;
}
bool is_visible(wmWindow *w)
{
  ++queries;
  return w->shown;
}
GHOST_Rect client_bounds(wmWindow *w)
{
  ++queries;
  return w->rect;
}
int2 WM_window_native_pixel_size(wmWindow *)
{
  return {1200, 900};
}
// Exercise both scheduling policies independently of the build host.
#ifdef TEST_GLASS_WIN32
#  undef __linux__
#  ifndef WIN32
#    define WIN32
#  endif
bool native_dirty = false;
bool Mixar_TakeWindowPlacementChange() {
  const bool dirty = native_dirty;
  native_dirty = false;
  return dirty;
}
#else
#  undef WIN32
#ifndef __linux__
#  define __linux__
#endif
#endif
#include "intern/wm_glass_placement.inc"

int main()
{
  wmWindowManager wm{
      {{0, {0, 0, 1200, 900}}, {1, {100, 300, 450, 580}}, {2, {110, 250, 300, 300}}}};
  auto update = [&] { wm_draw_mixar_glass_update(&wm); };
  update();
  auto &host = host_backdrops.at(&wm.windows.front().id);
  assert(queries == 6 && host.requested.valid() && wm.windows[0].do_draw);
  host.crop = host.requested;
  host.ready = true;
  for (auto &win : wm.windows)
    win.do_draw = false;
  for (int i = 0; i < 340; ++i) {
    now = i / 170.0;
    update();
  }
  assert(scans == 3 && queries == 6 && host.ready);
  now = 2.1;
  update();
  assert(queries == 12);
#ifndef TEST_GLASS_WIN32
  for (auto &win : wm.windows) {
    wm_glass_window_exposed(&win);
    update();
  }
  assert(queries == 12);
#endif
  assert(!wm.windows[0].do_draw && !wm.windows[1].do_draw);
  const int before = queries;
  wm.windows[1].rect.l_++;
  for (int i = 0; i < 100; ++i)
    placement_schedule.dirty = true;
  update();
  assert(queries == before + 6 && wm.windows[1].do_draw && host.ready);
  wm.windows[1].shown = wm.windows[2].shown = false;
  placement_schedule.dirty = true;
  update();
  assert(!host.ready && consumer_bounds.empty());
  const int hidden = queries;
#ifdef TEST_GLASS_WIN32
  wm.windows[1].shown = true;
  native_dirty = true;
  update();
  assert(!native_dirty && consumer_bounds.size() == 1 && host.requested.valid());
  wm.windows[1].shown = false;
  native_dirty = true;
  update();
  assert(consumer_bounds.empty());
  // An owner-driven restore may happen without a child visibility message.
  wm.windows[1].shown = wm.windows[2].shown = true;
  now += 2.1;
  update();
  assert(consumer_bounds.size() == 2);
  wm.windows.resize(1);
  placement_schedule.dirty = true;
  update();
  const int no_glass = queries;
  now += 60;
  update();
  assert(queries == no_glass && queries > hidden);
#else
  for (int i = 0; i < 1000; ++i) {
    now += 1;
    update();
  }
  assert(queries == hidden);
  wm.windows[1].shown = true;
  wm_glass_window_exposed(&wm.windows[1]);
  update();
  assert(queries > hidden && consumer_bounds.size() == 1);
#endif
  placement_schedule.check_again(now);
  now += 3;
  assert(placement_schedule.take(BLI_time_now_seconds));
  assert(!placement_schedule.take(BLI_time_now_seconds));
}
