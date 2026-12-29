# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run the real GPU integrator-state allocation code when the volume stack shrinks.

`PathTraceWorkGPU::alloc_integrator_soa` frees every per-path array and rebuilds
`integrator_state_gpu_`. The Blender pin only rewrote the volume stack entries below the
new size, so entries of a deeper, older stack kept pointing at freed device memory. The
Metal device dereferences and writes through every pointer of that struct on each render
step (`MetalDevice::const_copy_to`), which corrupted the heap (mixar-backend#2165).

No Blender build is needed: the four allocation functions are cut out of the source file
and compiled against small stand-ins for the device memory classes. The stand-in device
tracks which allocations are alive, as the Metal device's `MetalMem` map does.
"""
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
REL = Path('intern/cycles/integrator/path_trace_work_gpu.cpp')
OVERLAY = ROOT / 'src' / REL
UPSTREAM_ROOTS = (
    *([Path(os.environ['MIXAR_UPSTREAM_DIR'])] if os.environ.get('MIXAR_UPSTREAM_DIR') else []),
    ROOT / 'upstream',
    ROOT.parents[1] / 'upstream',  # .worktrees/<name> inside the main checkout
)
UPSTREAM = next((r / REL for r in UPSTREAM_ROOTS if (r / REL).exists()), None)
FIRST = 'void PathTraceWorkGPU::alloc_integrator_soa()'
AFTER = 'void PathTraceWorkGPU::alloc_work_memory()'


def allocation_functions(source):
    return source[source.index(FIRST):source.index(AFTER)]


def run_probe(source_text, tmp_path):
    compiler = shutil.which('c++')
    if not compiler:
        pytest.skip('Needs a C++ compiler')
    templates = tmp_path / 'kernel' / 'integrator'
    templates.mkdir(parents=True, exist_ok=True)
    (templates / 'state_template.h').write_text(STATE_TEMPLATE, encoding='utf-8')
    (templates / 'shadow_state_template.h').write_text(SHADOW_STATE_TEMPLATE, encoding='utf-8')
    source = tmp_path / 'probe.cpp'
    source.write_text(STUBS + allocation_functions(source_text) + CASES, encoding='utf-8')
    exe = tmp_path / 'probe.exe'
    subprocess.run(
        [compiler, '-std=c++17', f'-I{tmp_path}', '-o', str(exe), str(source)],
        check=True, capture_output=True, text=True)
    return subprocess.run([str(exe)], capture_output=True, text=True)


def test_no_pointer_to_freed_state_memory_after_the_volume_stack_shrinks(tmp_path):
    result = run_probe(OVERLAY.read_text(encoding='utf-8'), tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'stale=0 missing=0' in result.stdout


def test_probe_detects_the_stale_pointers_of_the_blender_pin(tmp_path):
    """Pin that the probe above fails on the code the overlay replaces."""
    if UPSTREAM is None:
        pytest.skip('upstream Blender source not found (set MIXAR_UPSTREAM_DIR)')
    upstream = UPSTREAM.read_text(encoding='utf-8')
    if upstream == OVERLAY.read_text(encoding='utf-8'):
        pytest.fail('upstream now equals the overlay: the pin has the fix, drop the overlay')
    result = run_probe(upstream, tmp_path)
    # Stack depth 4 -> 2 leaves entries 2 and 3 of both stacks, two arrays each.
    assert result.returncode == 1, result.stdout + result.stderr
    assert 'stale=8 missing=0' in result.stdout


# A cut-down integrator state: one plain struct and the volume stack array, in the same macro
# form as the real kernel/integrator/state_template.h.
STATE_TEMPLATE = r"""
KERNEL_STRUCT_BEGIN(path)
KERNEL_STRUCT_MEMBER(path, int, flag, KERNEL_FEATURE_PATH_TRACING)
KERNEL_STRUCT_END(path)
KERNEL_STRUCT_BEGIN(volume_stack)
KERNEL_STRUCT_ARRAY_MEMBER(volume_stack, int, object, KERNEL_FEATURE_VOLUME)
KERNEL_STRUCT_ARRAY_MEMBER(volume_stack, int, shader, KERNEL_FEATURE_VOLUME)
KERNEL_STRUCT_END_ARRAY(volume_stack,
                        KERNEL_STRUCT_VOLUME_STACK_SIZE,
                        KERNEL_STRUCT_VOLUME_STACK_SIZE)
"""

SHADOW_STATE_TEMPLATE = r"""
KERNEL_STRUCT_BEGIN(shadow_path)
KERNEL_STRUCT_MEMBER(shadow_path, int, flag, KERNEL_FEATURE_PATH_TRACING)
KERNEL_STRUCT_END(shadow_path)
KERNEL_STRUCT_BEGIN(shadow_volume_stack)
KERNEL_STRUCT_ARRAY_MEMBER(shadow_volume_stack, int, object, KERNEL_FEATURE_VOLUME)
KERNEL_STRUCT_ARRAY_MEMBER(shadow_volume_stack, int, shader, KERNEL_FEATURE_VOLUME)
KERNEL_STRUCT_END_ARRAY(shadow_volume_stack,
                        KERNEL_STRUCT_VOLUME_STACK_SIZE,
                        KERNEL_STRUCT_VOLUME_STACK_SIZE)
"""

STUBS = r"""
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <memory>
#include <set>
#include <string>
#include <vector>
using namespace std;

using device_ptr = uint64_t;
using uint = unsigned int;
#define MAX_VOLUME_STACK_SIZE 8
enum : uint64_t {
  KERNEL_FEATURE_PATH_TRACING = 1,
  KERNEL_FEATURE_VOLUME = 2,
  KERNEL_FEATURE_NODE_RAYTRACE = 4,
};
enum {
  DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE,
  DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE_RAYTRACE,
  DEVICE_GPU_KERNEL_INTEGRATOR_NUM,
};
struct IntegratorQueueCounter {
  int num_queued[DEVICE_GPU_KERNEL_INTEGRATOR_NUM];
};

/* Same shape as IntegratorStateGPU in kernel/integrator/state.h. */
struct IntegratorStateGPU {
#define KERNEL_STRUCT_BEGIN(name) struct {
#define KERNEL_STRUCT_MEMBER(parent_struct, type, name, feature) type *name;
#define KERNEL_STRUCT_ARRAY_MEMBER KERNEL_STRUCT_MEMBER
#define KERNEL_STRUCT_END(name) \
  } \
  name;
#define KERNEL_STRUCT_END_ARRAY(name, cpu_size, gpu_size) \
  } \
  name[gpu_size];
#define KERNEL_STRUCT_VOLUME_STACK_SIZE MAX_VOLUME_STACK_SIZE
#include "kernel/integrator/state_template.h"
#include "kernel/integrator/shadow_state_template.h"
#undef KERNEL_STRUCT_BEGIN
#undef KERNEL_STRUCT_MEMBER
#undef KERNEL_STRUCT_ARRAY_MEMBER
#undef KERNEL_STRUCT_END
#undef KERNEL_STRUCT_END_ARRAY
#undef KERNEL_STRUCT_VOLUME_STACK_SIZE
  IntegratorQueueCounter *queue_counter;
  int *sort_key_counter[DEVICE_GPU_KERNEL_INTEGRATOR_NUM];
  int *next_shadow_path_index;
  int *next_main_path_index;
  int *sort_partition_key_offsets;
  uint sort_partition_divisor;
};

/* The device hands out one tracked record per allocation, like MetalDevice's MetalMem. */
struct Device {
  set<device_ptr> live;
  device_ptr alloc()
  {
    const device_ptr pointer = device_ptr(new int(0));
    live.insert(pointer);
    return pointer;
  }
  void free(device_ptr pointer)
  {
    if (pointer) {
      live.erase(pointer);
      delete (int *)pointer;
    }
  }
};

struct device_memory {
  Device *device;
  device_ptr device_pointer = 0;
  explicit device_memory(Device *device) : device(device) {}
  virtual ~device_memory()
  {
    device->free(device_pointer);
  }
  size_t memory_size() const
  {
    return 0;
  }
};
template<typename T> struct device_only_memory : device_memory {
  device_only_memory(Device *device, const char *) : device_memory(device) {}
  void alloc_to_device(size_t)
  {
    device_pointer = device->alloc();
  }
};
template<typename T> struct device_vector : device_memory {
  vector<T> host;
  using device_memory::device_memory;
  size_t size() const
  {
    return host.size();
  }
  T *data()
  {
    return host.data();
  }
  void alloc(size_t num)
  {
    device->free(device_pointer);
    device_pointer = 0;
    host.assign(num, T());
  }
  void zero_to_device()
  {
    if (!device_pointer) {
      device_pointer = device->alloc();
    }
  }
  void copy_from_device() {}
};
template<typename T> struct gpu_state_storage {
  using gpu_type = T;
};

struct KernelFeatureRequest {
  uint64_t feature;
  explicit KernelFeatureRequest(uint64_t feature) : feature(feature) {}
  bool test(uint64_t kernel_features) const
  {
    return (kernel_features & feature) != 0;
  }
};
template<typename... Args> string string_printf(const char *format, Args... args)
{
  char buffer[256];
  snprintf(buffer, sizeof(buffer), format, args...);
  return buffer;
}
static string string_human_readable_size(size_t)
{
  return "";
}
static size_t divide_up(size_t x, size_t y)
{
  return (x + y - 1) / y;
}
#define LOG_LEVEL_TRACE 0
#define LOG_IS_ON(level) false
#define LOG_TRACE cerr
static size_t estimate_single_state_size(uint64_t, int)
{
  return 1;
}

struct DeviceQueue {
  int num_concurrent_states(size_t) const
  {
    return 1024;
  }
  int num_sort_partitions(int, int) const
  {
    return 1;
  }
  bool supports_local_atomic_sort() const
  {
    return false;
  }
};
struct DeviceScene {
  struct {
    int volume_stack_size = 2;
    uint64_t kernel_features = 0;
    int max_shaders = 4;
  } data;
};

struct PathTraceWorkGPU {
  Device *device_;
  DeviceScene *device_scene_;
  unique_ptr<DeviceQueue> queue_ = make_unique<DeviceQueue>();
  IntegratorStateGPU integrator_state_gpu_;
  vector<unique_ptr<device_memory>> integrator_state_soa_;
  uint64_t integrator_state_soa_kernel_features_ = 0;
  int integrator_state_soa_volume_stack_size_ = 0;
  device_vector<IntegratorQueueCounter> integrator_queue_counter_;
  device_vector<int> integrator_shader_sort_counter_;
  device_vector<int> integrator_shader_raytrace_sort_counter_;
  device_vector<int> integrator_shader_sort_prefix_sum_;
  device_vector<int> integrator_shader_sort_partition_key_offsets_;
  device_vector<int> integrator_next_main_path_index_;
  device_vector<int> integrator_next_shadow_path_index_;
  device_vector<int> queued_paths_;
  device_vector<int> num_queued_paths_;
  int max_num_paths_ = 0;
  int min_num_active_main_paths_ = 0;
  int num_sort_partitions_ = 0;

  PathTraceWorkGPU(Device *device, DeviceScene *device_scene)
      : device_(device),
        device_scene_(device_scene),
        integrator_queue_counter_(device),
        integrator_shader_sort_counter_(device),
        integrator_shader_raytrace_sort_counter_(device),
        integrator_shader_sort_prefix_sum_(device),
        integrator_shader_sort_partition_key_offsets_(device),
        integrator_next_main_path_index_(device),
        integrator_next_shadow_path_index_(device),
        queued_paths_(device),
        num_queued_paths_(device)
  {
    memset(&integrator_state_gpu_, 0, sizeof(integrator_state_gpu_));
  }

  void alloc_integrator_soa();
  void alloc_integrator_queue();
  void alloc_integrator_sorting();
  void alloc_integrator_path_split();
  void alloc_work_memory()
  {
    alloc_integrator_soa();
    alloc_integrator_queue();
    alloc_integrator_sorting();
    alloc_integrator_path_split();
  }
};

"""

CASES = r"""
/* What MetalDevice::const_copy_to("integrator_state") walks on every render step: all
 * pointers up to sort_partition_divisor. It writes through each one that is not null. */
static int count_stale(Device &device, const IntegratorStateGPU &state)
{
  const size_t pointer_count = offsetof(IntegratorStateGPU, sort_partition_divisor) /
                               sizeof(device_ptr);
  const device_ptr *pointers = (const device_ptr *)&state;
  int stale = 0;
  for (size_t i = 0; i < pointer_count; i++) {
    if (pointers[i] && !device.live.count(pointers[i])) {
      stale++;
    }
  }
  return stale;
}

/* Pointers the kernels always read must be set again after the struct is rebuilt. */
static int count_missing(const IntegratorStateGPU &state, const DeviceScene &scene)
{
  int missing = 0;
  missing += !state.path.flag + !state.shadow_path.flag;
  missing += !state.queue_counter + !state.next_shadow_path_index + !state.next_main_path_index;
  missing += !state.sort_key_counter[DEVICE_KERNEL_INTEGRATOR_SHADE_SURFACE];
  if (scene.data.kernel_features & KERNEL_FEATURE_VOLUME) {
    for (int i = 0; i < scene.data.volume_stack_size; i++) {
      missing += !state.volume_stack[i].object + !state.volume_stack[i].shader;
      missing += !state.shadow_volume_stack[i].object + !state.shadow_volume_stack[i].shader;
    }
  }
  return missing;
}

int main()
{
  Device device;
  DeviceScene scene;
  int stale = 0, missing = 0;
  {
    PathTraceWorkGPU work(&device, &scene);
    auto render_with = [&](uint64_t kernel_features, int volume_stack_size) {
      scene.data.kernel_features = kernel_features;
      scene.data.volume_stack_size = volume_stack_size;
      work.alloc_work_memory();
      stale += count_stale(device, work.integrator_state_gpu_);
      missing += count_missing(work.integrator_state_gpu_, scene);
    };
    const uint64_t surface = KERNEL_FEATURE_PATH_TRACING;
    const uint64_t volume = KERNEL_FEATURE_PATH_TRACING | KERNEL_FEATURE_VOLUME;
    /* No volume, then two overlapping volume objects, then both deleted. */
    render_with(surface, 2);
    render_with(volume, 4);
    render_with(surface, 2);
  }
  cout << "stale=" << stale << " missing=" << missing << " leaked=" << device.live.size() << "\n";
  return (stale || missing || !device.live.empty()) ? 1 : 0;
}
"""
