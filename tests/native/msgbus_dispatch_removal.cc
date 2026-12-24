/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Minimal runtime around the actual wm_message_bus.cc functions, injected by the Python test.
 *
 * Nothing is really freed here: MEM_delete poisons the block the way the macOS allocator does
 * (its `next` no longer leads to a subscriber) and remembers it, so a dispatch loop that keeps
 * using a removed subscriber fails the same way on every platform. */
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <unordered_set>
#include <vector>

using uint = unsigned int;
struct bContext;
struct GSet;
struct wmMsgBus;
struct wmMsgSubscribeKey;
struct wmMsgSubscribeValue;
struct wmMsgSubscribeValueLink;

#define BLI_assert(a) \
  do { \
    if (!(a)) { \
      fail("assert: " #a); \
    } \
  } while (0)
#define UNUSED_VARS_NDEBUG(...) ((void)0)
#define WM_MSG_TYPE_NUM 1

[[noreturn]] static void fail(const char *why)
{
  printf("FAIL %s\n", why);
  fflush(stdout);
  exit(1);
}

template<typename T> struct ListBaseT {
  T *first_ = nullptr, *last_ = nullptr;
  T *first() const { return first_; }
  bool is_empty() const { return first_ == nullptr; }
  struct Iterator {
    T *item;
    T &operator*() const { return *item; }
    Iterator &operator++()
    {
      item = item->next;
      return *this;
    }
    bool operator!=(const Iterator &other) const { return item != other.item; }
  };
  Iterator begin() const { return {first_}; }
  Iterator end() const { return {nullptr}; }
};

template<typename T> static void BLI_addtail(ListBaseT<T> *list, T *item)
{
  item->next = nullptr;
  item->prev = list->last_;
  (list->last_ ? list->last_->next : list->first_) = item;
  list->last_ = item;
}
template<typename T> static void BLI_remlink(ListBaseT<T> *list, T *item)
{
  (item->prev ? item->prev->next : list->first_) = item->next;
  (item->next ? item->next->prev : list->last_) = item->prev;
}

using wmMsgNotifyFn = void (*)(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *);
struct wmMsgSubscribeValue {
  void *owner;
  void *user_data;
  wmMsgNotifyFn notify;
  void (*free_data)(wmMsgSubscribeKey *, wmMsgSubscribeValue *);
  uint is_persistent : 1;
  uint tag : 1;
};
struct wmMsgSubscribeValueLink {
  wmMsgSubscribeValueLink *next, *prev;
  wmMsgSubscribeValue params;
};
struct wmMsg {
  uint type;
};
struct wmMsgSubscribeKey {
  wmMsgSubscribeKey *next, *prev;
  ListBaseT<wmMsgSubscribeValueLink> values;
  wmMsg msg;
};
struct wmMsgTypeInfo {
  struct {
    void (*key_free_fn)(void *);
  } gset;
};
struct wmMsgBus {
  GSet *messages_gset[WM_MSG_TYPE_NUM];
  ListBaseT<wmMsgSubscribeKey> messages;
  uint messages_tag_count;
};
struct GSet {
  std::unordered_set<wmMsgSubscribeKey *> keys;
};

static const wmMsg *wm_msg_subscribe_value_msg_cast(const wmMsgSubscribeKey *key)
{
  return &key->msg;
}
static void WM_msg_dump(wmMsgBus *, const char *) {}

/* What freed memory looks like: every use of it ends here. */
static void tombstone_notify(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *)
{
  fail("a freed subscriber was notified");
}
static wmMsgSubscribeValueLink g_tombstone_link = {&g_tombstone_link, nullptr, {}};
static wmMsgSubscribeKey g_tombstone_key;
static std::vector<wmMsgSubscribeValueLink *> g_freed_links;
static std::vector<wmMsgSubscribeKey *> g_freed_keys;
static wmMsgBus *g_freed_bus = nullptr;

static void poison(wmMsgSubscribeValueLink *link)
{
  link->next = link->prev = &g_tombstone_link;
  link->params = {};
  link->params.notify = tombstone_notify;
  link->params.tag = true;
}
static void MEM_delete(wmMsgSubscribeValueLink *link)
{
  poison(link);
  g_freed_links.push_back(link);
}
static void MEM_delete(wmMsgSubscribeKey *key)
{
  key->next = key->prev = &g_tombstone_key;
  key->values.first_ = key->values.last_ = &g_tombstone_link;
  g_freed_keys.push_back(key);
}
static void MEM_delete(wmMsgBus *mbus)
{
  mbus->messages.first_ = mbus->messages.last_ = &g_tombstone_key;
  mbus->messages_tag_count = 12345;
  g_freed_bus = mbus;
}

static void key_free(void *key_p)
{
  wmMsgSubscribeKey *key = static_cast<wmMsgSubscribeKey *>(key_p);
  while (wmMsgSubscribeValueLink *link = key->values.first()) {
    BLI_remlink(&key->values, link);
    MEM_delete(link);
  }
  MEM_delete(key);
}
static wmMsgTypeInfo wm_msg_types[WM_MSG_TYPE_NUM] = {{{key_free}}};

static bool BLI_gset_remove(GSet *gset, wmMsgSubscribeKey *key, void (*free_fn)(void *))
{
  const bool found = gset->keys.erase(key) != 0;
  free_fn(key);
  return found;
}
static void BLI_gset_free(GSet *gset, void (*free_fn)(void *))
{
  for (wmMsgSubscribeKey *key : gset->keys) {
    free_fn(key);
  }
  gset->keys.clear();
}

// PRODUCTION_FUNCTIONS

/* ---- the cases ---- */

static wmMsgBus *g_mbus = nullptr;
static int g_calls[8];
static int g_owner[8];

static void new_bus()
{
  g_mbus = new wmMsgBus{};
  g_mbus->messages_gset[0] = new GSet;
  g_tombstone_key.next = &g_tombstone_key;
  g_tombstone_key.values.first_ = g_tombstone_key.values.last_ = &g_tombstone_link;
  g_tombstone_link.params.notify = tombstone_notify;
  g_tombstone_link.params.tag = true;
  memset(g_calls, 0, sizeof(g_calls));
}

static wmMsgSubscribeKey *new_key()
{
  wmMsgSubscribeKey *key = new wmMsgSubscribeKey{};
  g_mbus->messages_gset[0]->keys.insert(key);
  BLI_addtail(&g_mbus->messages, key);
  return key;
}

static void subscribe(wmMsgSubscribeKey *key, int who, wmMsgNotifyFn notify)
{
  wmMsgSubscribeValueLink *link = new wmMsgSubscribeValueLink{};
  link->params.owner = &g_owner[who];
  link->params.notify = notify;
  BLI_addtail(&key->values, link);
}

static void publish(wmMsgSubscribeKey *key)
{
  for (wmMsgSubscribeValueLink &link : key->values) {
    if (!link.params.tag) {
      link.params.tag = true;
      g_mbus->messages_tag_count += 1;
    }
  }
}

static int who_of(wmMsgSubscribeValue *value)
{
  return int(static_cast<int *>(value->owner) - g_owner);
}
static void count(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  g_calls[who_of(value)]++;
}
/* The one-shot idiom: `bpy.msgbus.clear_by_owner(owner)` from the owner's own callback. */
static void remove_self(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  const int who = who_of(value);
  g_calls[who]++;
  WM_msgbus_clear_by_owner(g_mbus, &g_owner[who]);
}
/* Clear and subscribe again, what a panel does to re-arm itself. */
static void rearm(bContext *, wmMsgSubscribeKey *key, wmMsgSubscribeValue *value)
{
  const int who = who_of(value);
  g_calls[who]++;
  /* Another owner keeps the key alive in this case, so `key` may be used after the clear. */
  WM_msgbus_clear_by_owner(g_mbus, &g_owner[who]);
  subscribe(key, who, rearm);
}
static void remove_owner_3(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  g_calls[who_of(value)]++;
  WM_msgbus_clear_by_owner(g_mbus, &g_owner[3]);
}
/* A file load from a callback. */
static void destroy_bus(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  g_calls[who_of(value)]++;
  WM_msgbus_destroy(g_mbus);
}

static void expect(bool ok, const char *what)
{
  if (!ok) {
    fail(what);
  }
}

/* Removed blocks must be left exactly as MEM_delete left them. */
static void expect_freed_untouched()
{
  for (const wmMsgSubscribeValueLink *link : g_freed_links) {
    expect(link->params.tag && link->params.notify == tombstone_notify &&
               link->next == &g_tombstone_link,
           "a freed subscriber was written to");
  }
  expect(g_tombstone_link.params.tag, "freed memory was written to");
}

int main(int /*argc*/, char **argv)
{
  const std::string scenario = argv[1];
  new_bus();
  wmMsgSubscribeKey *key_a = new_key();
  wmMsgSubscribeKey *key_b = new_key();

  if (scenario == "plain") {
    subscribe(key_a, 0, count);
    subscribe(key_a, 1, count);
    subscribe(key_b, 2, count);
    publish(key_a);
    publish(key_b);
    WM_msgbus_handle(g_mbus, nullptr);
    expect(g_calls[0] == 1 && g_calls[1] == 1 && g_calls[2] == 1, "each subscriber once");
    WM_msgbus_handle(g_mbus, nullptr);
    expect(g_calls[0] == 1 && g_calls[1] == 1 && g_calls[2] == 1, "nothing on a second pass");
  }
  else if (scenario == "remove_self") {
    subscribe(key_a, 0, count);
    subscribe(key_a, 1, remove_self);
    subscribe(key_a, 2, count);
    subscribe(key_b, 4, count);
    publish(key_a);
    publish(key_b);
    WM_msgbus_handle(g_mbus, nullptr);
    expect(g_calls[1] == 1, "the remover ran once");
    expect(g_calls[0] == 1 && g_calls[2] == 1 && g_calls[4] == 1, "the others ran once each");
    publish(key_a);
    WM_msgbus_handle(g_mbus, nullptr);
    expect(g_calls[1] == 1 && g_calls[0] == 2 && g_calls[2] == 2, "the remover is gone");
  }
  else if (scenario == "remove_self_last_of_key") {
    /* The key goes with its only subscriber. */
    subscribe(key_a, 1, remove_self);
    subscribe(key_b, 4, count);
    publish(key_a);
    publish(key_b);
    WM_msgbus_handle(g_mbus, nullptr);
    expect(g_freed_keys.size() == 1 && g_freed_keys[0] == key_a, "the empty key was freed");
    expect(g_calls[1] == 1 && g_calls[4] == 1, "the next key was still notified");
  }
  else if (scenario == "rearm") {
    subscribe(key_a, 1, rearm);
    subscribe(key_a, 2, count);
    publish(key_a);
    WM_msgbus_handle(g_mbus, nullptr);
    expect(g_calls[1] == 1 && g_calls[2] == 1, "once each, the new subscription waits");
    publish(key_a);
    WM_msgbus_handle(g_mbus, nullptr);
    expect(g_calls[1] == 2 && g_calls[2] == 2, "the new subscription works");
  }
  else if (scenario == "remove_other") {
    subscribe(key_a, 0, remove_owner_3);
    subscribe(key_a, 3, count);
    subscribe(key_b, 3, count);
    subscribe(key_b, 2, count);
    publish(key_a);
    publish(key_b);
    WM_msgbus_handle(g_mbus, nullptr);
    expect(g_calls[0] == 1, "the remover ran once, not once per rescan");
    expect(g_calls[3] == 0 && g_calls[2] == 1, "removed ones never, the rest once");
  }
  else if (scenario == "destroy") {
    subscribe(key_a, 0, count);
    subscribe(key_a, 1, destroy_bus);
    subscribe(key_a, 2, count);
    subscribe(key_b, 4, count);
    publish(key_a);
    publish(key_b);
    WM_msgbus_handle(g_mbus, nullptr);
    expect(g_freed_bus == g_mbus, "the bus was destroyed");
    expect(g_calls[0] == 1 && g_calls[1] == 1 && g_calls[2] == 0 && g_calls[4] == 0,
           "dispatch stopped with the bus");
    expect(g_mbus->messages_tag_count == 12345, "the freed bus was not written to");
    expect_freed_untouched();
    printf("PASS %s\n", scenario.c_str());
    return 0;
  }
  else {
    fail("unknown scenario");
  }
  expect(g_mbus->messages_tag_count == 0, "nothing left tagged");
  expect_freed_untouched();
  printf("PASS %s\n", scenario.c_str());
  return 0;
}
