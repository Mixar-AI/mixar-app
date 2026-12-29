/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* A memfile-only stack has no mode references to resolve against live
 * objects. Its change list is independent of cursor positions. Cache the
 * list and last target membership, never a Keep/Restore decision. Push
 * and retirement discard both before folding any abandoned steps. */
struct SharedHistory {
  std::vector<uint64_t> serials;
  Map<uint32_t, std::string> names;
  IdChanges changes;
  uint64_t target_serial = 0;
  Set<uint32_t> present;
};
static std::unique_ptr<SharedHistory> shared_history;

/* A freshly matched partition already has the shared UIDs, names and
 * types. Only a cache populated with every live ID can avoid resolving
 * them through Main again. Verification uses the full pointer walk. */
template<typename Match>
static const IdChanges *partition_changes(const UndoStack *stack, int64_t count, Match matches)
{
  const char *verify = std::getenv("MIXAR_UNDO_VERIFY");
  if (!shared_history || shared_history->names.size() != count || (verify && STREQ(verify, "1"))) {
    return nullptr;
  }
  const auto &serials = shared_history->serials;
  size_t i = 0;
  for (const UndoStep &step : stack->steps) {
    if (!step_is_memfile(&step) || i + 2 > serials.size() ||
        serials[i] != uint64_t(step.mixar_serial) || serials[i + 1] != step.mixar_author_uid)
    {
      return nullptr;
    }
    i += 2;
  }
  if (i != serials.size()) {
    return nullptr;
  }
  for (const auto &item : shared_history->names.items()) {
    if (item.value.size() < 2 || !matches(item.key, item.value)) {
      return nullptr;
    }
  }
  return &shared_history->changes;
}

static const IdChanges &shared_changes(const UndoStack *stack,
                                       const Map<uint32_t, ID *> &watched,
                                       IdChanges &scratch)
{
  std::vector<uint64_t> serials;
  for (const UndoStep &step : stack->steps) {
    if (!step_is_memfile(&step) || !step.mixar_serial) {
      scratch = collect_id_changes(stack, watched);
      return scratch;
    }
    serials.push_back(step.mixar_serial);
    serials.push_back(step.mixar_author_uid);
  }
  bool hit = shared_history && shared_history->serials == serials &&
             shared_history->names.size() == watched.size();
  if (hit) {
    for (const auto item : watched.items()) {
      const auto *name = shared_history->names.lookup_ptr(item.key);
      if (!name || *name != (item.value ? item.value->name : "")) {
        hit = false;
        break;
      }
    }
  }
  if (hit) {
    const char *verify = std::getenv("MIXAR_UNDO_VERIFY");
    if (verify && STREQ(verify, "1")) {
      scratch = collect_id_changes(stack, watched);
      const bool ok = scratch == shared_history->changes;
      std::fprintf(stderr, "UNDO_SHARED result=%s\n", ok ? "ok" : "mismatch");
      if (!ok) {
        shared_history.reset();
        return scratch;
      }
    }
    return shared_history->changes;
  }
  shared_history = std::make_unique<SharedHistory>();
  shared_history->serials = std::move(serials);
  for (const auto item : watched.items()) {
    shared_history->names.add_new(item.key, std::string(item.value ? item.value->name : ""));
  }
  shared_history->changes = collect_id_changes(stack, watched);
  return shared_history->changes;
}

/* Only immutable memfile steps in this exact watched set qualify. */
template<typename Scan>
static const Set<uint32_t> &shared_presence(const IdChanges &changes,
                                            uint64_t serial,
                                            Set<uint32_t> &scratch,
                                            Scan scan)
{
  if (!serial || !shared_history || &changes != &shared_history->changes) {
    scan(scratch);
    return scratch;
  }
  auto &cache = *shared_history;
  if (cache.target_serial != serial) {
    cache.present.clear();
    scan(cache.present);
    cache.target_serial = serial;
  }
  else if (const char *verify = std::getenv("MIXAR_UNDO_VERIFY"); verify && STREQ(verify, "1")) {
    scan(scratch);
    const bool ok = scratch == cache.present;
    std::fprintf(stderr, "UNDO_SHARED_PRESENCE result=%s\n", ok ? "ok" : "mismatch");
    if (!ok) {
      cache.target_serial = 0;
      return scratch;
    }
  }
  return cache.present;
}
