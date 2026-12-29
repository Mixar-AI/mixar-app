/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>

namespace blender::outliner_stats {

/* Tree construction and RNA inspection both run on the UI thread. Keys are literals. */
inline thread_local std::map<std::string, uint64_t> counts;
inline thread_local const char *reason = nullptr;

inline bool decline(const char *why)
{
  ++counts[why];
  reason = why;
  return false;
}

inline void record(const char *path, const char *why = nullptr)
{
  ++counts[path];
  const char *profile = std::getenv("MIXAR_OUTLINER_PROFILE");
  if (profile && std::strcmp(profile, "1") == 0) {
    std::fprintf(stderr, "OUTLINER_PROFILE %s%s%s\n", path, why ? " reason=" : "", why ? why : "");
  }
}

inline std::string json()
{
  std::string result = "{";
  for (const auto &[name, count] : counts) {
    if (result.size() > 1) {
      result += ',';
    }
    result += "\"" + name + "\":" + std::to_string(count);
  }
  return result + "}";
}

}  // namespace blender::outliner_stats
