# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins the handling of a Vulkan texture pool allocation that fails (mixar-backend#2130).

`VKTexturePool::acquire_texture_impl` (`src/source/blender/gpu/vulkan/vk_texture_pool.cc`) binds
pooled textures to segments of device memory it allocates 64 MiB at a time. Upstream checks
`vmaAllocateMemory` with a debug assertion only, so a release build bound an image to the null
allocation: Windows/AMD crashes at address 0x4C in `VmaAllocator_T::BindImageMemory <-
VKImageCache::get_or_create <- VKTexturePool::acquire_texture_impl` on 4.5.2 and 4.5.5.

The overlay is upstream's file plus `MIXAR-2130` fenced hunks: a failed allocation leaves the
handle empty, an allocation padded to the pool size is retried at the image's own size, and when
there is still no memory the texture is deleted and the pool returns nullptr before any bind."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
POOL = ROOT / "src/source/blender/gpu/vulkan/vk_texture_pool.cc"
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
MARKED = re.compile(r"[ \t]*/\* MIXAR-2130 begin \*/\n.*?[ \t]*/\* MIXAR-2130 end \*/\n", re.S)

# The pool's real allocation and segment methods and its new-allocation branch, compiled against a
# VMA that fails any request over `budget`. Assertions are compiled out, as in a release build.
HARNESS = r"""
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <list>
#include <optional>
#include <vector>

#define BLI_assert(...)
#define BLI_assert_unreachable()
#define UNUSED_VARS_NDEBUG(...)
#define CLOG_ERROR(...)
constexpr int VK_NULL_HANDLE = 0, VK_SUCCESS = 0, VK_ERROR_OUT_OF_DEVICE_MEMORY = -2;
constexpr int VMA_ALLOCATION_CREATE_CAN_ALIAS_BIT = 1, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT = 1,
              VMA_ALLOCATION_CREATE_USER_DATA_COPY_STRING_BIT = 2, G_DEBUG_GPU = 1;
struct { int debug; } G;
using VkResult = int;
using VkDeviceSize = uint64_t;
struct VkMemoryRequirements { VkDeviceSize size, alignment; uint32_t memoryTypeBits; };
struct VmaAllocationCreateInfo {
  int flags, preferredFlags; uint32_t memoryTypeBits; float priority; void *pUserData;
};
struct Info { VkDeviceSize offset, size; uint32_t memoryType; };
struct VKMemorySegment { VkDeviceSize offset, size; };
VkDeviceSize ceil_to_multiple_ul(VkDeviceSize a, VkDeviceSize b) { return (a + b - 1) / b * b; }
struct VKDevice { int mem_allocator_get() { return 1; } };
struct VKBackend { VKDevice device; static VKBackend &get() { static VKBackend b; return b; } };
std::vector<VkDeviceSize> requests;
VkDeviceSize budget;
int discarded, live, binds;
bool incompatible;
int vmaAllocateMemory(int, VkMemoryRequirements *req, VmaAllocationCreateInfo *, int *out, Info *info)
{
  requests.push_back(req->size);
  if (req->size > budget) return VK_ERROR_OUT_OF_DEVICE_MEMORY;  /* Outputs untouched, as VMA. */
  *out = 42;
  *info = {256, req->size, incompatible ? 2u : 1u};
  return VK_SUCCESS;
}
struct VKDiscardPool {
  static VKDiscardPool &discard_pool_get() { static VKDiscardPool pool; return pool; }
  void discard_allocation(int id) { assert(id == 42); ++discarded; }
};
struct Texture { Texture() { ++live; } ~Texture() { --live; } };
struct VKTexturePool {
  static constexpr VkDeviceSize allocation_size = 1 << 26;
  struct AllocationHandle {
    int allocation = VK_NULL_HANDLE;
    Info allocation_info{};
    std::list<VKMemorySegment> segments;
    void alloc(VkMemoryRequirements);
    void free();
    std::optional<VKMemorySegment> acquire(VkMemoryRequirements);
    void release(VKMemorySegment);
  };
  std::vector<AllocationHandle> entries;
  void add(AllocationHandle handle) { entries.push_back(handle); }
  Texture *acquire(VkMemoryRequirements requirements) {
    auto &allocations_ = *this;
    auto *texture = new Texture;
    struct { int allocation; VKMemorySegment segment; } image_info{};
@FRESH@
    /* Both `VKImageCache::get_or_create` and the uncached path bind with this handle. */
    ++binds;
    assert(image_info.allocation == 42 && image_info.segment.offset == 0);
    assert(image_info.segment.size == requirements.size);
    return texture;
  }
};
@METHODS@
int main() {
  VKTexturePool pool;
  constexpr VkDeviceSize block = VKTexturePool::allocation_size;
  VkMemoryRequirements small{4096, 256, 2};

  /* No memory at all: the padded request, then the image's own size, then no texture. */
  budget = 0;
  assert(!pool.acquire(small));
  assert((requests == std::vector<VkDeviceSize>{block, 4096}));
  assert(!binds && !live && !discarded && pool.entries.empty());

  /* A request that was not padded is not retried. */
  requests.clear();
  assert(!pool.acquire({block, 256, 2}));
  assert(requests.size() == 1 && !binds && !live && pool.entries.empty());

  /* An allocation that cannot hold the image is given back, never bound. */
  budget = block;
  incompatible = true;
  assert(!pool.acquire(small));
  assert(!binds && !live && discarded == 1 && pool.entries.empty());
  incompatible = false;

  /* Only the padding does not fit: the image is bound to an allocation of its own size. */
  requests.clear();
  budget = 4096;
  Texture *texture = pool.acquire(small);
  assert(texture && binds == 1 && pool.entries.size() == 1);
  assert((requests == std::vector<VkDeviceSize>{block, 4096}));
  VKTexturePool::AllocationHandle &handle = pool.entries.front();
  assert(handle.allocation_info.size == 4096 && !handle.acquire(small));
  handle.release({0, 4096});
  assert(handle.acquire(small).value().offset == 0);
  delete texture;

  /* Memory available: one padded allocation, as upstream. */
  requests.clear();
  budget = block;
  texture = pool.acquire(small);
  assert(texture && binds == 2 && (requests == std::vector<VkDeviceSize>{block}));
  assert(pool.entries.back().acquire(small).value().offset == 4096);
  delete texture;
  assert(!live);
}
"""


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _upstream_pool():
    # A linked worktree (`<checkout>/.worktrees/<name>`) has no submodule checkout of its own;
    # read the main checkout's, as `settings.sh` does.
    for base in (ROOT, ROOT.parents[1], ROOT.parents[1] / "mixar-texture-painting"):
        path = base / "upstream/source/blender/gpu/vulkan/vk_texture_pool.cc"
        if path.exists():
            return path
    return None


def _program(source: str) -> str:
    methods = source[source.index("std::optional<VKMemorySegment> VKTexturePool::AllocationHandle"):
                     source.index("VKTexturePool::VKTexturePool()")]
    start = source.index("  /* If no compatible region was found, allocate new memory. */")
    fresh = source[start:source.index("  /* Generate debug label name, attempt", start)]
    return HARNESS.replace("@FRESH@", fresh).replace("@METHODS@", methods)


def _run(source: str, tmp_path: Path) -> subprocess.CompletedProcess:
    compiler = shutil.which("g++") or shutil.which("clang++")
    if not compiler:
        pytest.skip("no C++ compiler")
    path = tmp_path / "pool.cc"
    path.write_text(_program(source), encoding="utf-8")
    exe = tmp_path / "pool.bin"
    subprocess.run([compiler, "-std=c++20", "-w", str(path), "-o", str(exe)], check=True)
    return subprocess.run([str(exe)], capture_output=True, text=True)


def test_a_failed_allocation_is_retried_unpadded_and_never_bound(tmp_path):
    result = _run(_read(POOL), tmp_path)
    assert result.returncode == 0, result.stderr


def test_upstream_binds_the_null_allocation(tmp_path):
    """The same program must fail on upstream's file, or it proves nothing about the overlay."""
    upstream = _upstream_pool()
    if upstream is None:
        pytest.skip("no upstream checkout")
    result = _run(_read(upstream), tmp_path)
    assert result.returncode != 0


def test_the_overlay_only_adds_the_marked_hunks_to_upstream():
    """Keep the overlay insert-only so an upstream bump is a re-copy."""
    upstream = _upstream_pool()
    if upstream is None:
        pytest.skip("no upstream checkout")
    ov = _read(POOL)
    assert MIXAR_SPDX in ov
    assert len(MARKED.findall(ov)) == 3
    assert MARKED.sub("", ov.replace(MIXAR_SPDX, "", 1)) == _read(upstream)
