/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: Apache-2.0 */
#pragma once

#include <algorithm>
#include <cerrno>
#include <charconv>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <sstream>
#include <string>
#ifdef __linux__
#  include <sched.h>
#  include <unistd.h>
#endif

/* Shared by Blender and standalone Cycles. No dependency on either runtime. */
namespace mixar_cpu {

inline int64_t positive(const std::string &s)
{
  int64_t n = 0;
  const char *end = s.data() + s.size();
  auto parsed = std::from_chars(s.data(), end, n);
  return parsed.ec == std::errc{} && parsed.ptr == end && n > 0 ? n : 0;
}

inline int quota(int limit, const std::string &dir, bool unified, bool reference)
{
  std::string q, p, extra;
  if (unified) {
    std::ifstream file(dir + "/cpu.max");
    if (!(file >> q >> p) || file >> extra) {
      return limit;
    }
  }
  else {
    std::ifstream amount(dir + "/cpu.cfs_quota_us"), period(dir + "/cpu.cfs_period_us");
    if (!(amount >> q) || amount >> extra || !(period >> p) || period >> extra) {
      return limit;
    }
  }
  const int64_t amount = positive(q), period = positive(p);
  if (!amount || !period) {
    return limit; /* Includes max and -1. */
  }
  const int64_t count = reference ? 1 + (amount - 1) / period :
                                    amount / period + (amount % period != 0);
  return int(std::min<int64_t>(limit, count));
}

inline bool cpu_controller(const std::string &list)
{
  return ("," + list + ",").find(",cpu,") != std::string::npos;
}

inline int effective(int visible,
                     int affinity,
                     const std::string &root = "",
                     bool reference = false)
{
  int limit = std::max(visible, 1);
  if (affinity > 0) {
    limit = std::min(limit, affinity);
  }
  std::string v1, v2, line;
  std::ifstream groups(root + "/proc/self/cgroup");
  while (std::getline(groups, line)) {
    const size_t a = line.find(':'), b = line.find(':', a + 1);
    if (a == std::string::npos || b == std::string::npos) {
      continue;
    }
    const auto path = line.substr(b + 1);
    if (path.empty() || path[0] != '/' || (path + "/").find("/../") != std::string::npos) {
      continue;
    }
    if (line.substr(0, b) == "0:") {
      v2 = path;
    }
    else if (cpu_controller(line.substr(a + 1, b - a - 1))) {
      v1 = path;
    }
  }
  auto scan = [&](const std::string &mount, const std::string &base, bool unified) {
    std::string path = unified ? v2 : v1;
    if (base != "/") {
      if (path == base) {
        path.clear();
      }
      else if (path.compare(0, base.size() + 1, base + "/") == 0) {
        path.erase(0, base.size());
      }
    }
    /* A parent can impose a tighter limit than the current cgroup. */
    while (path.size() > 1) {
      limit = quota(limit, root + mount + path, unified, reference);
      path.resize(path.rfind('/'));
    }
    limit = quota(limit, root + mount, unified, reference);
  };
  bool found_v1 = false, found_v2 = false;
  std::ifstream mounts(root + "/proc/self/mountinfo");
  while (std::getline(mounts, line)) {
    const size_t split = line.find(" - ");
    if (split == std::string::npos) {
      continue;
    }
    std::istringstream left(line.substr(0, split)), right(line.substr(split + 3));
    std::string skip, base, mount, type, options;
    if (!(left >> skip >> skip >> skip >> base >> mount) || !(right >> type >> skip >> options)) {
      continue;
    }
    if (type == "cgroup2") {
      scan(mount, base, true);
      found_v2 = true;
    }
    else if (type == "cgroup" && cpu_controller(options)) {
      scan(mount, base, false);
      found_v1 = true;
    }
  }
  if (!found_v2) {
    scan("/sys/fs/cgroup", "/", true);
  }
  if (!found_v1) {
    scan("/sys/fs/cgroup/cpu", "/", false);
    scan("/sys/fs/cgroup/cpu,cpuacct", "/", false);
  }
  return limit;
}

#ifdef __linux__
inline bool enabled()
{
  const char *policy = std::getenv("MIXAR_CPU_LIMIT");
  return !policy || std::strcmp(policy, "0") != 0;
}

inline int affinity_count()
{
  /* A fixed cpu_set_t can truncate a sparse mask on large hosts. */
  for (int size = CPU_SETSIZE; size <= (1 << 20); size *= 2) {
    const size_t bytes = CPU_ALLOC_SIZE(size);
    auto *set = CPU_ALLOC(size);
    if (!set) {
      break;
    }
    const int result = sched_getaffinity(0, bytes, set);
    const int count = result == 0 ? CPU_COUNT_S(bytes, set) : 0;
    CPU_FREE(set);
    if (result == 0 || errno != EINVAL) {
      return count;
    }
  }
  return 0;
}

inline int system_limit()
{
  static const int cached = [] {
    const int visible = std::max(1, int(sysconf(_SC_NPROCESSORS_ONLN)));
    if (!enabled()) {
      return visible;
    }
    const int mask = affinity_count();
    const int count = effective(visible, mask);
    const char *policy = std::getenv("MIXAR_CPU_LIMIT");
    if (policy && !std::strcmp(policy, "verify")) {
      const int ref = effective(visible, mask, "", true);
      std::fprintf(stderr, "MIXAR_CPU_LIMIT result=%s visible=%d affinity=%d threads=%d\n",
                   ref == count ? "ok" : "mismatch", visible, mask, count);
      return ref;
    }
    return count;
  }();
  return cached;
}
#endif
}  // namespace mixar_cpu
