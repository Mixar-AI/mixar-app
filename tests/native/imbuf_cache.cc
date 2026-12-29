// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
//
// SPDX-License-Identifier: GPL-2.0-or-later

/* Standalone cache test. Use stack images with an owner reference so an
 * unexpected eviction is observable without dereferencing freed memory. */
#include <atomic>
#include <cstdio>
#include <thread>
#include "IMB_cache.hh"
#include "IMB_imbuf.hh"
#include "IMB_imbuf_types.hh"
#include "MEM_CacheLimiterC-Api.h"

namespace blender {
void IMB_refImBuf(ImBuf *image)
{
  std::atomic_ref(image->refcounter).fetch_add(1);
}
void IMB_freeImBuf(ImBuf *image)
{
  if (std::atomic_ref(image->refcounter).fetch_sub(1) <= 0) {
    std::abort();
  }
}
size_t IMB_get_size_in_memory(const ImBuf *)
{
  return 4096;
}

static ImBufCache *make_cache()
{
  return IMB_cache_create(
      "test", sizeof(int),
      [](const void *p) { return uint(*static_cast<const int *>(p)); },
      [](const void *a, const void *b) {
        return *static_cast<const int *>(a) != *static_cast<const int *>(b);
      });
}

static void pressure()
{
  auto *cache = make_cache();
  ImBuf image{};
  int key = 1;
  for (int i = 0; i < 1000; i++) {
    IMB_cache_put(cache, &key, &image);
    IMB_cache_remove(cache, &key);
  }
  IMB_cache_free(cache);
}

static void evict()
{
  std::thread first(pressure), second(pressure);
  first.join();
  second.join();
}

static bool verify()
{
  auto *cache = make_cache();
  ImBuf image{};
  int key = 0;
  IMB_cache_put(cache, &key, &image);
  auto *iter = IMB_cacheIter_new(cache);
  IMB_cacheIter_free(IMB_cacheIter_new(cache));
  evict();
  bool ok = !IMB_cacheIter_done(iter) && IMB_cacheIter_getImBuf(iter) == &image;
  IMB_cacheIter_step(iter);
  IMB_cacheIter_free(iter);
  evict();
  ok &= image.refcounter == 0;

  IMB_cache_put(cache, &key, &image);
  bool visited = false;
  IMB_cache_cleanup(cache, [](ImBuf *buffer, void *, void *data) {
    evict();
    *static_cast<bool *>(data) = buffer && buffer->refcounter == 1;
    return false;
  }, &visited);
  evict();
  ok &= visited && image.refcounter == 0;
  IMB_cache_free(cache);
  return ok;
}
}  // namespace blender

int main()
{
  using namespace blender;
  IMB_cache_init();
  MEM_CacheLimiter_set_maximum(1);
  bool ok = verify();
  IMB_cache_destruct();
  std::puts(ok ? "PASS" : "FAIL: wrong buffer lifetime under eviction pressure");
  return ok ? 0 : 1;
}
