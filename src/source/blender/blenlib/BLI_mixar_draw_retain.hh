/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* No draw dependency. Writers can run on evaluation, IO or GPU threads.
 * Epochs invalidate all readers, never transfer ownership or synchronize a draw.
 * As for a normal draw, mutation of the active graph/batches during submission
 * is forbidden. No lock or object pointer is shared between views. */
#include <array>
#include <atomic>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

namespace blender::draw_retain {

enum class Mode { Off, On, Verify };

inline Mode parse(const char *value)
{
  if (!value || std::strcmp(value, "1") == 0) {
    return Mode::On;
  }
  return std::strcmp(value, "verify") == 0 ? Mode::Verify : Mode::Off;
}

inline Mode mode()
{
  static const Mode setting = parse(std::getenv("MIXAR_DRAW_RETAIN"));
  return setting;
}

enum class Reason {
  Hit,
  Disabled,
  Context,
  Engine,
  Mode,
  Graph,
  View,
  Shading,
  Finished,
  Cold,
  Forced,
  Relations,
  Mutation,
  Batch,
  Settings,
  Instance,
  Object,
  Count
};

inline constexpr const char *names[] = {"hit",
                                        "disabled",
                                        "context",
                                        "engine",
                                        "mode",
                                        "graph",
                                        "view",
                                        "shading",
                                        "finished",
                                        "cold",
                                        "forced",
                                        "relations",
                                        "mutation",
                                        "batch",
                                        "settings",
                                        "instance",
                                        "object"};
static_assert(std::size(names) == size_t(Reason::Count));

inline std::atomic<uint64_t> relations{0}, mutation{0}, batch{0}, contexts{0}, forced{0};

struct Epochs {
  uint64_t reset = forced.load();
  uint64_t context = contexts.load();
  uint64_t graph = relations.load();
  uint64_t edit = mutation.load();
  uint64_t geometry = batch.load();

  Reason changed(const Epochs &other) const
  {
    if (reset != other.reset) {
      return Reason::Forced;
    }
    if (context != other.context) {
      return Reason::Context;
    }
    if (graph != other.graph) {
      return Reason::Relations;
    }
    if (edit != other.edit) {
      return Reason::Mutation;
    }
    return geometry != other.geometry ? Reason::Batch : Reason::Hit;
  }
};

/* Compare the small, view-independent settings byte for byte. A hash collision
 * must never authorize a hit. Opaque addresses are identity tokens only. */
struct Key {
  Epochs epochs;
  const void *graph = nullptr;
  uint64_t evaluation = 0;
  std::vector<unsigned char> settings;

  void bytes(const void *data, size_t length)
  {
    const auto *p = static_cast<const unsigned char *>(data);
    settings.insert(settings.end(), p, p + length);
  }

  template<typename... T> void add(const T &...values)
  {
    (bytes(&values, sizeof(values)), ...);
  }
};

/* Diagnostic only. Never used to admit a frame. */
struct Digest {
  uint64_t value = 14695981039346656037ULL;
  void bytes(const void *data, size_t size)
  {
    const auto *p = static_cast<const unsigned char *>(data);
    for (size_t i = 0; i < size; ++i) {
      value = (value ^ p[i]) * 1099511628211ULL;
    }
  }
  template<typename T> void add(const T &v)
  {
    bytes(&v, sizeof(v));
  }
  bool operator==(const Digest &) const = default;
};

struct Signature {
  Digest objects, matrices, bounds, infos, materials, groups, prototypes;
  Digest geometry, relations, shading;
  /* Every CPU group transition, before visibility or GPU counting. */
  template<typename Command, typename Group, typename Prototype>
  void record_draw(const void *pass, const Command &cmd, const Group &group, const Prototype &draw)
  {
    groups.add(pass);
    groups.add(cmd.uuid);
    groups.add(cmd.group_first);
    groups.add(group.next);
    groups.add(group.len);
    groups.add(group.front_facing_len);
    groups.add(group.desc.gpu_batch);
    if (const auto *batch = group.desc.gpu_batch) {
      geometry.add(batch->verts);
      geometry.add(batch->elem);
      geometry.add(batch->prim_type);
    }
    groups.add(group.desc.vertex_first);
    groups.add(unsigned(group.desc.vertex_len));
    groups.add(unsigned(group.desc.expand_prim_type));
    groups.add(unsigned(group.desc.expand_prim_len));
    prototypes.add(draw);
  }

  bool operator==(const Signature &) const = default;
};

inline thread_local Signature *recording = nullptr;

/* Limit command reuse to engine submission. Callbacks and other draw contexts
 * must never inherit it. */
inline thread_local bool replay = false;

struct ReplayScope {
  bool previous = replay;
  explicit ReplayScope(bool enabled)
  {
    replay = enabled;
  }
  ~ReplayScope()
  {
    replay = previous;
  }
};

struct Slot {
  bool replaying = false;
  bool valid = false;
  bool gpu_subdiv = false;
  Key saved;
  Signature signature;

  bool matches(Reason decision, Reason completed, const Signature &other) const
  {
    return decision != Reason::Hit || (completed == Reason::Hit && signature == other);
  }

  Reason decide(Reason gate, const Key &key) const
  {
    if (gate != Reason::Hit) {
      return gate;
    }
    if (!key.graph || !key.evaluation || key.settings.empty()) {
      return Reason::Graph;
    }
    if (!valid) {
      return Reason::Cold;
    }
    if (key.graph != saved.graph || key.evaluation != saved.evaluation) {
      return Reason::Graph;
    }
    const Reason change = saved.epochs.changed(key.epochs);
    if (change != Reason::Hit) {
      return change;
    }
    return saved.settings == key.settings ? Reason::Hit : Reason::Settings;
  }
};

struct Counters {
  std::atomic<uint64_t> reused{0}, full{0}, verified{0}, mismatches{0};
  std::atomic<uint64_t> gpu_subdiv_hits{0};
  std::array<std::atomic<uint64_t>, size_t(Reason::Count)> refused{};

  void count(Reason reason, bool verify, bool mismatch, bool gpu_subdiv = false)
  {
    if (reason == Reason::Hit && gpu_subdiv && !mismatch) {
      ++gpu_subdiv_hits;
    }
    if (reason == Reason::Hit && !verify) {
      ++reused;
      return;
    }
    ++full;
    if (reason == Reason::Hit) {
      ++verified;
      if (mismatch) {
        ++mismatches;
      }
    }
    else {
      ++refused[size_t(reason)];
    }
  }

  std::string json() const
  {
    std::string result = "{\"reused\":" + std::to_string(reused.load()) +
                         ",\"full\":" + std::to_string(full.load()) +
                         ",\"verified\":" + std::to_string(verified.load()) +
                         ",\"gpu_subdiv_hits\":" + std::to_string(gpu_subdiv_hits.load()) +
                         ",\"mismatches\":" + std::to_string(mismatches.load()) + ",\"refused\":{";
    for (size_t i = 1; i < refused.size(); ++i) {
      result += (i == 1 ? "\"" : ",\"") + std::string(names[i]) +
                "\":" + std::to_string(refused[i].load());
    }
    return result + "}}";
  }
};

inline Counters counters;

}  // namespace blender::draw_retain
