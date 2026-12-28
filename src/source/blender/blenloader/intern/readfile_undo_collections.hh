/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* A cached instance expansion can contain a retired object even when the
 * direct children are byte-identical. Clear populated caches on BOTH reader
 * paths after rebuilding parent links. The blanket Main cache helper tags
 * every collection for geometry evaluation, including empty caches. */
static void invalidate_collections(Main &main)
{
  for (Collection &collection : main.collections) {
    if (collection.id.tag & ID_TAG_UNDO_OLD_ID_REREAD_IN_PLACE) {
      BKE_collection_object_cache_free(&main, &collection, 0);
    }
    else if (collection.flag &
             (COLLECTION_HAS_OBJECT_CACHE | COLLECTION_HAS_OBJECT_CACHE_INSTANCED))
    {
      BKE_collection_object_cache_free(&main, &collection, LIB_ID_CREATE_NO_DEG_TAG);
    }
  }
}
