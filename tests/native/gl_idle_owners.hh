/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <future>

struct TicketMutex {};
TicketMutex *BLI_ticket_mutex_alloc() { return new TicketMutex; }
void BLI_ticket_mutex_free(TicketMutex *ticket) { delete ticket; }
void BLI_ticket_mutex_lock(TicketMutex *) { assert(false); }
void BLI_ticket_mutex_unlock(TicketMutex *) { assert(false); }
const auto main_id = std::this_thread::get_id();
bool BLI_thread_is_main() { return std::this_thread::get_id() == main_id; }
constexpr int GPU_BACKEND_OPENGL = 1;
static int backend = GPU_BACKEND_OPENGL;
int GPU_backend_get_type() { return backend; }

#include "draw/intern/draw_context_lock.hh"

struct ContextShared {
  blender::DrawContextLock mutex_;
  GHOST_IContext *system_gpu_context_;
  GPUContext *blender_gpu_context_;
};
static ContextShared *viewport_context, *preview_context;
struct WinRuntime {
  void *gpuctx;
  bool ghostwin;
};
struct wmWindow {
  WinRuntime *runtime;
};
struct WMRuntime {
  wmWindow *windrawable;
};
struct wmWindowManager {
  WMRuntime *runtime;
  wmWindow windows[2];
};
static WMRuntime runtime;
static int changes;
struct Mixar_StallScope {
  Mixar_StallScope(const char *, const char *) {}
};

GPUContext *GPU_context_active_get() { return GLContext::get(); }
void GPU_context_active_set(GPUContext *ctx)
{
  GLContext::current = static_cast<GLContext *>(ctx);
  if (ctx) {
    assert(GLContext::current_buffer_context());
    GPU_mixar_gl_buffers_drain();
    ++changes;
  }
}
int GPU_framebuffer_active_get() { return 0; }
int GPU_framebuffer_back_get() { return 0; }
void WM_system_gpu_context_activate(GHOST_IContext *ctx) { GHOST_IContext::current = ctx; }
void WM_system_gpu_context_release(GHOST_IContext *ctx)
{
  assert(GHOST_IContext::current == ctx);
  GHOST_IContext::current = nullptr;
}
void wm_window_reset_drawable()
{
  if (runtime.windrawable) {
    auto *ctx = static_cast<GLContext *>(runtime.windrawable->runtime->gpuctx);
    WM_system_gpu_context_activate(ctx->ghost_context_);
    GPU_context_active_set(ctx);
  }
}
static wmWindow *dpi_owner;
void wm_window_make_drawable(wmWindowManager *, wmWindow *win, bool set_dpi = true)
{
  if (set_dpi) {
    dpi_owner = win;
  }
  runtime.windrawable = win;
  wm_window_reset_drawable();
}
void wm_window_clear_drawable(wmWindowManager *)
{
  runtime.windrawable = nullptr;
  GPU_context_active_set(nullptr);
}

#include "gl_idle_entry_points.inc"

static void test_idle_owners()
{
  GHOST_IContext g0, g1, g2, g3;
  GLContext host{{10}, &g0}, hidden{{11}, &g1}, draw{{12}, &g2}, preview{{13}, &g3};
  WinRuntime w0{&host, true}, w1{&hidden, true};
  wmWindowManager wm{&runtime, {{&w0}, {&w1}}};
  ContextShared viewport{{}, &g2, &draw}, background{{}, &g3, &preview};
  viewport_context = &viewport;
  preview_context = &background;
  viewport.mutex_.init();
  background.mutex_.init();
  auto &queue = gl_buffers;
  for (int i = 10; i <= 13; ++i) {
    queue.add_context(i);
  }
  wm_window_make_drawable(&wm, &wm.windows[0]);
  const int start = changes;
  for (int i = 0; i < 1000; i++) {
    wm_gl_drain_buffers(&wm);
  }
  assert(changes == start);
  GLContext::buffer_free(42, 11);
  GLContext::buffer_free(43, 12);
  GLContext::buffer_free(44, 13);
  backend = 2;
  wm_gl_drain_buffers(&wm);
  assert(changes == start);
  backend = GPU_BACKEND_OPENGL;

  std::promise<void> held, release;
  std::thread render([&] {
    std::lock_guard lock(background.mutex_);
    held.set_value();
    release.get_future().wait();
  });
  held.get_future().wait();
  wm_gl_drain_buffers(&wm);
  assert(deleted[deleted.size() - 2] == std::make_pair(11, 42u));
  assert(deleted.back() == std::make_pair(12, 43u));
  assert(queue.pending(13) && GLContext::current_buffer_context() == &host);
  release.set_value();
  render.join();
  wm_gl_drain_buffers(&wm);
  assert(deleted.back() == std::make_pair(13, 44u));
  assert(!queue.pending() && GLContext::current_buffer_context() == &host);
  assert(runtime.windrawable == &wm.windows[0]);
  wm_window_clear_drawable(&wm);
  GLContext::buffer_free(45, 11);
  wm_gl_drain_buffers(&wm);
  assert(!queue.pending() && !runtime.windrawable && !GPU_context_active_get());
  assert(dpi_owner == &wm.windows[0]);
  for (int i = 10; i <= 13; ++i) {
    queue.drain(i, true, DeleteGLBuffers{});
  }
}
