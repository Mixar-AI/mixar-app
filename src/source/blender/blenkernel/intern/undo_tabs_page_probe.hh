/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Included inside blender. Other consumers need the full intrusive list. */
static UndoTabsMemfileGetFn compact_memfile = nullptr;

void BKE_undo_tabs_memfile_getter_set(UndoTabsMemfileGetFn fn, UndoTabsMemfileGetFn compact)
{
  g_memfile_get = fn;
  compact_memfile = compact;
}

static UndoTabsMemfileGetFn probe_getter(const UndoStep *source,
                                          const UndoStep *target,
                                          const UndoOwnerMap *partition,
                                          const UndoOwnerMap *live,
                                          uint32_t tab_uid,
                                          const Main *bmain)
{
  const auto &bindings = undo_tabs::bindings;
  auto get = g_memfile_get;
  const char *policy = std::getenv("MIXAR_UNDO_PAGE_PROBE");
  if (compact_memfile && !(policy && STREQ(policy, "0")) &&
      (source->next == target || target->next == source) && step_is_memfile(source) &&
      step_is_memfile(target) && partition == live &&
      undo_tabs_same_partition(source->mixar_owners, live) &&
      live->single_scene == tab_uid && !live->shared &&
      (bmain->libraries.is_empty() || !g_partial.reuse.walk.sessions.is_empty()) &&
      bindings.after.is_empty() && !std::getenv("MIXAR_UNDO_REREAD_ALL"))
  {
    const auto *a = compact_memfile(source), *b = compact_memfile(target);
    if (a && b && (a->pages || b->pages) && b->shared_storage && a->shared_storage == b->shared_storage) {
      get = compact_memfile;
    }
  }
  return get;
}

bool undo_tabs_verified_libraries()
{
  return g_partial.reuse.libraries_verified;
}

Span<ID *> undo_tabs_user_inventory()
{
  return g_partial.reuse.user_inventory;
}
