/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#ifdef __linux__
void wm_glass_window_exposed(wmWindow *win)
{
  /* GHOST also generates exposes for ordinary pixel damage. Only look for
   * a remap if this host or consumer was absent at the last measurement. */
  GPUContext *context = window_context(win);
  if (placement_schedule.dirty || !context ||
      consumer_bounds.find(context) != consumer_bounds.end())
  {
    return;
  }
  const auto host = host_backdrops.find(context);
  if ((host != host_backdrops.end() && !host->second.visible) || is_glass_window(win)) {
    placement_schedule.dirty = true;
  }
}
#endif

void wm_draw_mixar_glass_update(wmWindowManager *wm)
{
#ifdef WIN32
  placement_schedule.dirty |= Mixar_TakeWindowPlacementChange();
#endif
  if (!placement_schedule.take([] { return BLI_time_now_seconds(); })) {
    return;
  }
  Mixar_StallScope scope("window", "glass_geometry");
  for (auto &entry : host_backdrops) {
    entry.second.requested = {};
    entry.second.measured = false;
    entry.second.dirty = false;
  }
  for (wmWindow &win : wm->windows) {
    GPUContext *child = window_context(&win);
    if (!child || !is_glass_window(&win)) {
      consumer_bounds.erase(child);
      continue;
    }
#ifdef WIN32
    /* Also detect a silent restore when all owned windows were hidden. */
    placement_schedule.check_again(BLI_time_now_seconds());
#endif
    if (!is_visible(&win)) {
      consumer_bounds.erase(child);
      continue;
    }
#ifdef __linux__
    placement_schedule.check_again(BLI_time_now_seconds());
#endif
    wmWindow *host = host_window(wm, &win);
    GPUContext *parent = window_context(host);
    if (!parent || !WM_window_get_active_screen(host)) {
      consumer_bounds.erase(child);
      continue;
    }
    HostBackdrop &b = host_backdrops[parent];
    if (!b.measured) {
      b.measured = true;
      b.visible = is_visible(host);
      if (b.visible) {
        const GHOST_Rect bounds = client_bounds(host);
        const int2 size = WM_window_native_pixel_size(host);
        if (b.extent != size || b.bounds.getWidth() != bounds.getWidth() ||
            b.bounds.getHeight() != bounds.getHeight())
        {
          b.ready = false;
          b.crop = {};
        }
        b.extent = size;
        b.bounds = bounds;
      }
    }
    if (!b.visible) {
      consumer_bounds.erase(child);
      continue;
    }
    GHOST_Rect offset = client_bounds(&win);
    b.requested.include(b.bounds, offset, b.extent.x, b.extent.y);
    offset.l_ -= b.bounds.l_;
    offset.r_ -= b.bounds.l_;
    offset.t_ -= b.bounds.b_;
    offset.b_ -= b.bounds.b_;
    const auto old = consumer_bounds.find(child);
    if (old == consumer_bounds.end() || old->second.host != parent ||
        old->second.offset.l_ != offset.l_ || old->second.offset.t_ != offset.t_ ||
        old->second.offset.r_ != offset.r_ || old->second.offset.b_ != offset.b_)
    {
      consumer_bounds[child] = {parent, offset};
      WM_window_get_active_screen(&win)->do_draw = true;
    }
  }
  for (wmWindow &win : wm->windows) {
    const auto host = host_backdrops.find(window_context(&win));
    if (host == host_backdrops.end()) {
      continue;
    }
    HostBackdrop &b = host->second;
    if (!b.requested.valid()) {
      b.ready = false;
      b.crop = {};
    }
    else if (!(b.crop == b.requested)) {
      b.ready = false;
      WM_window_get_active_screen(&win)->do_draw = true;
    }
  }
}
