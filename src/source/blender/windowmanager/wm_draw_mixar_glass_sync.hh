/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "BLI_assert.hh"
#include "GPU_context.hh"
#include "GPU_state.hh"

namespace blender {

/** Order glass reads and writes across windows. Independent streams chain
 * single-use fences through every consumer. Vulkan shares a device timeline
 * and image state tracker across graphs. Only teardown needs CPU completion. */
class MixarGlassSync {
 private:
  GPUFence *pending_ = nullptr;
  bool vulkan_pending_ = false;

 public:
  MixarGlassSync() = default;
  MixarGlassSync(const MixarGlassSync &) = delete;
  MixarGlassSync &operator=(const MixarGlassSync &) = delete;

  void wait_for_access()
  {
    if (pending_ != nullptr) {
      GPU_fence_wait(pending_);
      GPU_fence_free(pending_);
      pending_ = nullptr;
    }
  }

  void signal()
  {
    BLI_assert(pending_ == nullptr);
    if (GPU_backend_get_type() == GPU_BACKEND_VULKAN) {
      /* Submit before another window can sample or overwrite this image.
       * VKContext::flush submits just like VKFence::signal. A second flush
       * would submit an empty graph, and VKFence::wait would block the CPU. */
      GPU_flush();
      vulkan_pending_ = true;
      return;
    }
    pending_ = GPU_fence_create();
    GPU_fence_signal(pending_);
    GPU_flush();
  }

  /** Called with the closing window's context current, before freeing textures. */
  void drain()
  {
    if (vulkan_pending_) {
      /* The new submission waits on every earlier submission on this device. */
      GPU_finish();
      vulkan_pending_ = false;
      return;
    }
    wait_for_access();
  }
};

}  // namespace blender
