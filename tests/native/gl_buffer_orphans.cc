/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include <cassert>
#include <thread>
#include <utility>
#include <vector>

#include "gpu/opengl/gl_buffer_orphans.hh"

using blender::gpu::GLBufferOrphans;
using GLuint = unsigned int;
using GLsync = int *;
#define BLI_assert assert

struct GHOST_IContext {
  static thread_local GHOST_IContext *current;
  static GHOST_IContext *getActiveDrawingContext() { return current; }
};
thread_local GHOST_IContext *GHOST_IContext::current = nullptr;

struct GPUContext {
  int context_id;
};
GPUContext *unwrap(GPUContext *ctx) { return ctx; }

struct GLContext : GPUContext {
  GHOST_IContext *ghost_context_;
  static thread_local GLContext *current;
  static GLContext *get() { return current; }
  static GLContext *current_buffer_context();
  static void buffer_create(GLuint &, int &);
  static void buffer_free(GLuint, int, GLsync = nullptr);
};
thread_local GLContext *GLContext::current = nullptr;
using Context = GLContext;

static std::vector<std::pair<int, GLuint>> deleted;
static std::vector<std::pair<int, GLsync>> fences;
static GLuint next_id = 1;
static int calls = 0;

static void glGenBuffers(int n, GLuint *id)
{
  assert(n == 1 && GLContext::current_buffer_context());
  *id = next_id++;
}
static void glDeleteSync(GLsync fence)
{
  assert(GLContext::current_buffer_context());
  fences.emplace_back(GLContext::get()->context_id, fence);
}
static void check_reentry();
static void glDeleteBuffers(int n, const GLuint *ids)
{
  assert(GLContext::current_buffer_context());
  /* Re-enter the registry to catch dispatch under its lock. */
  check_reentry();
  ++calls;
  for (int i = 0; i < n; ++i) {
    assert(ids[i] != 0);
    deleted.emplace_back(GLContext::get()->context_id, ids[i]);
  }
}

/* Extracted production entry points, with the above fake GL and thread-local contexts. */
#include "gl_buffer_entry_points.inc"

static void check_reentry()
{
  gl_buffers.pending(GLContext::get()->context_id);
}

static void activate(GLContext &ctx)
{
  GLContext::current = &ctx;
  GHOST_IContext::current = ctx.ghost_context_;
  GPU_mixar_gl_buffers_drain();
}

#include "gl_idle_owners.hh"

int main()
{
  GHOST_IContext g0, g1, g2;
  GLContext draw{{0}, &g0}, pill{{1}, &g1}, hidden{{2}, &g2};
  auto &queue = gl_buffers;
  for (int i = 0; i < 3; ++i) {
    queue.add_context(i);
  }

  activate(draw);
  constexpr int count = 120000;
  std::vector<GLuint> ids(count);
  std::vector<int> owners(count, -1);
  for (int i = 0; i < count; ++i) {
    GLContext::buffer_create(ids[i], owners[i]);
    assert(owners[i] == 0);
  }
  activate(pill);
  for (int i = 0; i < count; ++i) {
    GLContext::buffer_free(ids[i], owners[i]);
  }
  GLContext::buffer_free(0, -1);
  activate(pill);
  assert(calls == 0 && GPU_mixar_gl_buffers_pending(&draw));
  assert(!GPU_mixar_gl_buffers_pending(&pill));
  activate(draw);
  assert(calls == 1 && deleted.size() == count);
  for (int i = 0; i < count; ++i) {
    assert(deleted[i] == std::make_pair(0, ids[i]));
  }
  for (int i = 0; i < 1000; ++i) {
    activate(draw);
  }
  assert(calls == 1 && !queue.pending());

  /* Name reuse, context switching between SSBO and staging allocation, no GL on workers. */
  next_id = 1;
  GLuint ssbo, staging;
  int ssbo_owner, staging_owner, fence;
  GLContext::buffer_create(ssbo, ssbo_owner);
  activate(hidden);
  GLContext::buffer_create(staging, staging_owner);
  std::thread worker([&] {
    GLContext::buffer_free(ssbo, ssbo_owner);
    GLContext::buffer_free(staging, staging_owner, &fence);
    GPU_mixar_gl_buffers_drain();
  });
  worker.join();
  assert(calls == 1 && fences.empty());
  activate(draw);
  assert(deleted.back() == std::make_pair(0, ssbo));
  assert(queue.pending(2) && !queue.pending(0));
  /* Platform switched before GPU_context_active_set. */
  GLContext::current = &hidden;
  GPU_mixar_gl_buffers_drain();
  assert(fences.empty());
  GHOST_IContext::current = &g2;
  queue.drain(2, true, DeleteGLBuffers{});
  assert(deleted.back() == std::make_pair(2, staging));
  assert(fences.size() == 1 && fences.front() == std::make_pair(2, &fence));

  /* Retired owner with no active context goes to the next live context. */
  std::thread late([] { GLContext::buffer_free(77, 2); });
  late.join();
  activate(pill);
  assert(deleted.back() == std::make_pair(1, 77u));
  const int before = calls;
  for (GLuint i = 0; i < 1025; ++i) {
    GLContext::buffer_free(1000 + i, 1);
  }
  assert(calls == before + 4);
  GLContext::buffer_create(ssbo, ssbo_owner);
  assert(calls == before + 5 && !queue.pending());

  /* A producer can race the final drain. Each id must be delivered exactly once. */
  const size_t base = deleted.size();
  std::thread racing([] {
    for (GLuint i = 1; i <= count; ++i) {
      GLContext::buffer_free(i, 1);
    }
  });
  queue.drain(1, true, DeleteGLBuffers{});
  racing.join();
  activate(draw);
  assert(!queue.pending() && deleted.size() == base + count);
  std::vector<bool> seen(count + 1);
  for (size_t i = base; i < deleted.size(); ++i) {
    const auto [ctx, id] = deleted[i];
    assert((ctx == 1 || ctx == 0) && id <= count && !seen[id]);
    seen[id] = true;
  }
  queue.drain(0, true, DeleteGLBuffers{});
  queue.end_share_group(10);
  std::thread stale([] { GLContext::buffer_free(42, 0); });
  stale.join();
  assert(!queue.pending());
  test_idle_owners();
}
