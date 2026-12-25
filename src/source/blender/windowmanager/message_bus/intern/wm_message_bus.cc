/* SPDX-FileCopyrightText: 2023 Blender Authors
 * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup wm
 */

#include <cstdint>
#include <cstring>

#include "CLG_log.h"

#include "MEM_guardedalloc.h"

#include "BLI_listbase.hh"
#include "BLI_utildefines.hh"
#include "BLI_vector.hh"

#include "BLI_ghash.hh"

#include "WM_types.hh"

#include "message_bus/intern/wm_message_bus_intern.hh"
#include "message_bus/wm_message_bus.hh"

namespace blender {

/* -------------------------------------------------------------------------- */
/** \name Public API
 * \{ */

static wmMsgTypeInfo wm_msg_types[WM_MSG_TYPE_NUM] = {{{nullptr}}};

/**
 * Mixar (mixar-backend#2132): what a running #WM_msgbus_handle works on. Its callbacks may free
 * any subscriber, and the allocator may give the block to the next one that subscribes, so an
 * address alone does not tell the two apart. Whatever frees a subscriber clears it here first: an
 * entry that is still set is the subscriber that was recorded. Main thread only, like the bus.
 */
struct MsgBusDispatch {
  struct Subscriber {
    /** Lives as long as `msg_lnk` does. */
    wmMsgSubscribeKey *key;
    wmMsgSubscribeValueLink *msg_lnk;
  };
  /** Everyone who was subscribed when the call started, in the order they are notified. */
  Vector<Subscriber> subscribers;
  /** Who was subscribed by the callback that is running. */
  Vector<wmMsgSubscribeValueLink *> added;
  /** The call this one runs in: resizing a window from a callback dispatches again. */
  MsgBusDispatch *outer = nullptr;
};
static MsgBusDispatch *g_dispatch = nullptr;

/* Mixar: how many buses were destroyed so far, to learn that a callback destroyed this one. */
static uint64_t g_msgbus_destroys = 0;

/** Mixar: call before freeing a subscriber. */
static void wm_msgbus_dispatch_forget(const wmMsgSubscribeValueLink *msg_lnk)
{
  for (MsgBusDispatch *dispatch = g_dispatch; dispatch; dispatch = dispatch->outer) {
    for (MsgBusDispatch::Subscriber &subscriber : dispatch->subscribers) {
      if (subscriber.msg_lnk == msg_lnk) {
        subscriber.msg_lnk = nullptr;
      }
    }
    for (wmMsgSubscribeValueLink *&added : dispatch->added) {
      if (added == msg_lnk) {
        added = nullptr;
      }
    }
  }
}

using wmMsgTypeInitFn = void (*)(wmMsgTypeInfo *);

static wmMsgTypeInitFn wm_msg_init_fn[WM_MSG_TYPE_NUM] = {
    WM_msgtypeinfo_init_rna,
    WM_msgtypeinfo_init_static,
    WM_msgtypeinfo_init_remote_io,
};

void WM_msgbus_types_init()
{
  for (uint i = 0; i < WM_MSG_TYPE_NUM; i++) {
    wm_msg_init_fn[i](&wm_msg_types[i]);
  }
}

wmMsgBus *WM_msgbus_create()
{
  wmMsgBus *mbus = MEM_new_zeroed<wmMsgBus>(__func__);
  const uint gset_reserve = 512;
  for (uint i = 0; i < WM_MSG_TYPE_NUM; i++) {
    wmMsgTypeInfo *info = &wm_msg_types[i];
    mbus->messages_gset[i] = BLI_gset_new_ex(
        info->gset.hash_fn, info->gset.cmp_fn, __func__, gset_reserve);
  }
  return mbus;
}

void WM_msgbus_destroy(wmMsgBus *mbus)
{
  g_msgbus_destroys++;
  for (uint i = 0; i < WM_MSG_TYPE_NUM; i++) {
    wmMsgTypeInfo *info = &wm_msg_types[i];
    BLI_gset_free(mbus->messages_gset[i], info->gset.key_free_fn);
  }
  MEM_delete(mbus);
}

void WM_msgbus_clear_by_owner(wmMsgBus *mbus, void *owner)
{
  wmMsgSubscribeKey *msg_key, *msg_key_next;
  for (msg_key = mbus->messages.first(); msg_key; msg_key = msg_key_next) {
    msg_key_next = msg_key->next;

    wmMsgSubscribeValueLink *msg_lnk_next;
    for (wmMsgSubscribeValueLink *msg_lnk = msg_key->values.first(); msg_lnk;
         msg_lnk = msg_lnk_next)
    {
      msg_lnk_next = msg_lnk->next;
      if (msg_lnk->params.owner == owner) {
        if (msg_lnk->params.free_data) {
          msg_lnk->params.free_data(msg_key, &msg_lnk->params);
        }
        BLI_remlink(&msg_key->values, msg_lnk);
        wm_msgbus_dispatch_forget(msg_lnk);
        MEM_delete(msg_lnk);
      }
    }

    if (msg_key->values.is_empty()) {
      const wmMsg *msg = wm_msg_subscribe_value_msg_cast(msg_key);
      wmMsgTypeInfo *info = &wm_msg_types[msg->type];
      BLI_remlink(&mbus->messages, msg_key);
      bool ok = BLI_gset_remove(mbus->messages_gset[msg->type], msg_key, info->gset.key_free_fn);
      BLI_assert(ok);
      UNUSED_VARS_NDEBUG(ok);
    }
  }
}

void WM_msg_dump(wmMsgBus *mbus, const char *info_str)
{
  printf(">>>> %s\n", info_str);
  for (wmMsgSubscribeKey &key : mbus->messages) {
    const wmMsg *msg = wm_msg_subscribe_value_msg_cast(&key);
    const wmMsgTypeInfo *info = &wm_msg_types[msg->type];
    info->repr(stdout, &key);
  }
  printf("<<<< %s\n", info_str);
}

void WM_msgbus_handle(wmMsgBus *mbus, bContext *C)
{
  if (mbus->messages_tag_count == 0) {
    // printf("msgbus: skipping\n");
    return;
  }

  if (false) {
    WM_msg_dump(mbus, __func__);
  }

  /* Mixar (mixar-backend#2132): a notify callback may remove subscribers, its own included
   * (`bpy.msgbus.clear_by_owner` from a Python callback, an ID or a region freed by it), or load
   * a file, which destroys the whole bus. Upstream then kept using the freed link: it cleared its
   * tag and read its `next`, which the allocator had already overwritten on macOS.
   *
   * So go once through those who are subscribed now, and skip the ones removed on the way. Who
   * subscribes during the call is not among them, or a callback that subscribes again and then
   * writes the property it watches would be notified for ever. */
  const uint64_t destroys = g_msgbus_destroys;
  MsgBusDispatch dispatch;
  for (wmMsgSubscribeKey &key : mbus->messages) {
    for (wmMsgSubscribeValueLink &msg_lnk : key.values) {
      dispatch.subscribers.append({&key, &msg_lnk});
    }
  }
  dispatch.outer = g_dispatch;
  g_dispatch = &dispatch;

  for (MsgBusDispatch::Subscriber &subscriber : dispatch.subscribers) {
    if (subscriber.msg_lnk == nullptr || !subscriber.msg_lnk->params.tag) {
      continue;
    }
    subscriber.msg_lnk->params.notify(C, subscriber.key, &subscriber.msg_lnk->params);

    if (destroys != g_msgbus_destroys) {
      /* The bus is gone with all its subscribers (`mbus` is freed), nothing is left to do. */
      g_dispatch = dispatch.outer;
      return;
    }
    /* What a callback writes itself does not come back to it: upstream clears the tag after the
     * callback, not before. Same for who it subscribed, which may be itself again. */
    dispatch.added.append(subscriber.msg_lnk);
    for (wmMsgSubscribeValueLink *msg_lnk : dispatch.added) {
      if (msg_lnk) {
        msg_lnk->params.tag = false;
      }
    }
    dispatch.added.clear();
  }
  g_dispatch = dispatch.outer;
  /* Who was notified before a later callback wrote is still tagged and hears of that write with
   * the next call that has something to do, as in upstream. */
  mbus->messages_tag_count = 0;
}

wmMsgSubscribeKey *WM_msg_subscribe_with_key(wmMsgBus *mbus,
                                             const wmMsgSubscribeKey *msg_key_test,
                                             const wmMsgSubscribeValue *msg_val_params)
{
  const uint type = wm_msg_subscribe_value_msg_cast(msg_key_test)->type;
  const wmMsgTypeInfo *info = &wm_msg_types[type];
  wmMsgSubscribeKey *key;

  BLI_assert(wm_msg_subscribe_value_msg_cast(msg_key_test)->id != nullptr);

  void **r_key;
  if (!BLI_gset_ensure_p_ex(mbus->messages_gset[type], msg_key_test, &r_key)) {
    *r_key = info->gset.key_duplicate_fn(msg_key_test);
    key = static_cast<wmMsgSubscribeKey *>(*r_key);
    BLI_addtail(&mbus->messages, key);
  }
  else {
    key = static_cast<wmMsgSubscribeKey *>(*r_key);
    for (wmMsgSubscribeValueLink &msg_lnk : key->values) {
      if ((msg_lnk.params.notify == msg_val_params->notify) &&
          (msg_lnk.params.owner == msg_val_params->owner) &&
          (msg_lnk.params.user_data == msg_val_params->user_data))
      {
        return key;
      }
    }
  }

  wmMsgSubscribeValueLink *msg_lnk = MEM_new_uninitialized<wmMsgSubscribeValueLink>(__func__);
  msg_lnk->params = *msg_val_params;
  BLI_addtail(&key->values, msg_lnk);
  if (g_dispatch) { /* Mixar. */
    g_dispatch->added.append(msg_lnk);
  }
  return key;
}

void WM_msg_publish_with_key(wmMsgBus *mbus, wmMsgSubscribeKey *msg_key)
{
  CLOG_DEBUG(WM_LOG_MSGBUS_SUB,
             "tagging subscribers: (ptr=%p, len=%d)",
             msg_key,
             msg_key->values.count());

  for (wmMsgSubscribeValueLink &msg_lnk : msg_key->values) {
    if (false) { /* Make an option? */
      msg_lnk.params.notify(nullptr, msg_key, &msg_lnk.params);
    }
    else {
      /* Mixar: count who is tagged already too (see the end of #WM_msgbus_handle). Upstream does
       * not, so with nobody else to notify the dispatch was skipped and they never heard of it. The
       * count only says that something was published, it is not lowered with the tags. */
      msg_lnk.params.tag = true;
      mbus->messages_tag_count += 1;
    }
  }
}

void WM_msg_id_update(wmMsgBus *mbus, ID *id_src, ID *id_dst)
{
  for (uint i = 0; i < WM_MSG_TYPE_NUM; i++) {
    wmMsgTypeInfo *info = &wm_msg_types[i];
    if (info->update_by_id != nullptr) {
      info->update_by_id(mbus, id_src, id_dst);
    }
  }
}

void WM_msg_id_remove(wmMsgBus *mbus, const ID *id)
{
  for (uint i = 0; i < WM_MSG_TYPE_NUM; i++) {
    wmMsgTypeInfo *info = &wm_msg_types[i];
    if (info->remove_by_id != nullptr) {
      info->remove_by_id(mbus, id);
    }
  }
}

/** \} */

/* -------------------------------------------------------------------------- */
/** \name Internal API
 *
 * \note While we could have a separate type for ID's, use RNA since there is enough overlap.
 * \{ */

void wm_msg_subscribe_value_free(wmMsgSubscribeKey *msg_key, wmMsgSubscribeValueLink *msg_lnk)
{
  if (msg_lnk->params.free_data) {
    msg_lnk->params.free_data(msg_key, &msg_lnk->params);
  }
  BLI_remlink(&msg_key->values, msg_lnk);
  wm_msgbus_dispatch_forget(msg_lnk);
  MEM_delete(msg_lnk);
}

/** \} */

}  // namespace blender
