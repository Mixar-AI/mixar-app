/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <map>
#include <set>

namespace blender {
struct ID;
struct Main;

/* For synchronous, insertion-only sequences. Existing local IDs must stay
 * alive and keep their names. Never span a graph update or user callback. */
struct IDInsertBatch {
  struct Less {
    bool operator()(const ID *a, const ID *b) const;
  };
  std::map<short, std::multiset<ID *, Less>> order;
};

class IDInsertScope {
  IDInsertScope *previous_;

 public:
  Main &main;
  IDInsertBatch &batch;
  IDInsertScope(Main &main, IDInsertBatch &batch);
  ~IDInsertScope();
  IDInsertScope(const IDInsertScope &) = delete;
  IDInsertScope &operator=(const IDInsertScope &) = delete;
};
}  // namespace blender
