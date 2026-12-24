// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: GPL-2.0-or-later
#include <cassert>
#include <cstdint>
#include <mutex>
#include <thread>
#include <utility>
#include <vector>

#define BLI_assert assert
#define ELEM(x, a, b) ((x) == (a) || (x) == (b))

namespace blender::gpu {
using Mutex = std::mutex;
template<typename T> struct Vector : std::vector<T> {
  using std::vector<T>::vector;
  bool is_empty() const { return this->empty(); }
  void append(T value) { this->push_back(value); }
  T pop_last()
  {
    T value = this->back();
    this->pop_back();
    return value;
  }
};
using VkDescriptorPool = int;
using VkDescriptorSetLayout = int;
using VkDescriptorSet = int;
enum VkResult { VK_SUCCESS, VK_ERROR_OUT_OF_POOL_MEMORY, VK_ERROR_FRAGMENTED_POOL, Other };
enum {
  VK_NULL_HANDLE,
  VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
  VK_DESCRIPTOR_TYPE_STORAGE_IMAGE,
  VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,
  VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER,
  VK_DESCRIPTOR_TYPE_UNIFORM_TEXEL_BUFFER,
  VK_DESCRIPTOR_TYPE_INPUT_ATTACHMENT,
  VK_DESCRIPTOR_TYPE_ACCELERATION_STRUCTURE_KHR,
  VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO,
  VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO,
};
struct VkDescriptorPoolSize {
  int type;
  uint32_t count;
};
struct VkDescriptorPoolCreateInfo {
  int sType;
  uint32_t maxSets, poolSizeCount;
  VkDescriptorPoolSize *pPoolSizes;
};
struct VkDescriptorSetAllocateInfo {
  int sType;
  VkDescriptorPool descriptorPool;
  int descriptorSetCount;
  const VkDescriptorSetLayout *pSetLayouts;
};
bool GPU_ray_query_support() { return false; }
class VKDescriptorPools;
class VKContext {
 public:
  static VKContext *get()
  {
    static VKContext ctx;
    return &ctx;
  }
  struct {
    std::vector<int> retired;
    void discard_descriptor_pool_for_reuse(int pool, VKDescriptorPools *)
    {
      retired.push_back(pool);
    }
  } discard_pool;
};
int created = 0, used[10] = {};
VkResult next_result = VK_SUCCESS;
class VKDevice {
 public:
  int vk_handle() const { return 1; }
  struct {
    void vkCreateDescriptorPool(int, VkDescriptorPoolCreateInfo *info, void *, int *pool) const
    {
      assert(info->maxSets == 250);
      *pool = ++created;
    }
    void vkResetDescriptorPool(int, int pool, int) const { used[pool] = 0; }
    void vkDestroyDescriptorPool(int, int, void *) const {}
    VkResult vkAllocateDescriptorSets(int, VkDescriptorSetAllocateInfo *info, int *out) const
    {
      assert(info->descriptorSetCount == 1 && *info->pSetLayouts == 42);
      if (next_result != VK_SUCCESS) {
        return std::exchange(next_result, VK_SUCCESS);
      }
      *out = info->descriptorPool;
      ++used[*out];
      return VK_SUCCESS;
    }
  } functions;
};
struct VKBackend {
  VKDevice device;
  static VKBackend &get()
  {
    static VKBackend backend;
    return backend;
  }
};
}  // namespace blender::gpu

#include "descriptor_methods.inc"

int main()
{
  using namespace blender::gpu;
  VKDescriptorPools pools;
  const VKDevice &device = VKBackend::get().device;
  const auto &retired = VKContext::get()->discard_pool.retired;
  pools.init(device);
  auto take = [&](int pool, int count) {
    while (count--) {
      assert(pools.allocate(42) == pool);
      assert(used[pool] <= 250);
    }
  };
  take(1, 125);
  pools.init(device);
  next_result = Other;
  assert(pools.allocate(42) == VK_NULL_HANDLE);
  take(1, 125);
  take(2, 21);
  assert(retired == std::vector<int>{1});
  std::thread([&] { pools.recycle(retired[0]); }).join();
  take(2, 229);
  take(1, 250);
  take(3, 15);
  next_result = VK_ERROR_OUT_OF_POOL_MEMORY;
  take(4, 250);
  take(5, 1);
  next_result = VK_ERROR_FRAGMENTED_POOL;
  take(6, 250);
  assert((retired == std::vector<int>{1, 2, 1, 3, 4, 5}));
}
