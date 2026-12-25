/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Minimal runtime around the actual wm_message_bus.cc, injected by the Python test without its
 * includes.
 *
 * Nothing is really freed here: MEM_delete poisons the block the way the macOS allocator does
 * (its `next` no longer leads to a subscriber) and remembers it, so a dispatch loop that keeps
 * using a removed subscriber fails the same way on every platform. The second argument picks what
 * happens to the block afterwards: "strict" never hands it out again, "reuse" gives it to the
 * very next subscriber, as a real allocator often does. */
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

using uint = unsigned int;

[[noreturn]] static void fail(const std::string &why)
{
  printf("FAIL %s\n", why.c_str());
  fflush(stdout);
  exit(1);
}

/* The app's release builds have no asserts. */
static int g_failed_asserts = 0;
#define BLI_assert(a) \
  do { \
    if (!(a)) { \
      g_failed_asserts++; \
    } \
  } while (0)
#define UNUSED_VARS_NDEBUG(...) ((void)0)
#define CLOG_DEBUG(...) ((void)0)
#define WM_MSG_TYPE_NUM 3

namespace blender {

struct bContext;
struct wmMsgBus;
struct wmMsgSubscribeKey;
struct wmMsgSubscribeValue;
struct wmMsgSubscribeValueLink;
/* Stands for the ID (and property) a key is about. */
struct ID {
  int unused;
};

template<typename T> struct ListBaseT {
  T *first_ = nullptr, *last_ = nullptr;
  T *first() const
  {
    return first_;
  }
  bool is_empty() const
  {
    return first_ == nullptr;
  }
  struct Iterator {
    T *item;
    T &operator*() const
    {
      return *item;
    }
    Iterator &operator++()
    {
      item = item->next;
      return *this;
    }
    bool operator!=(const Iterator &other) const
    {
      return item != other.item;
    }
  };
  Iterator begin() const
  {
    return {first_};
  }
  Iterator end() const
  {
    return {nullptr};
  }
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

template<typename T> struct Vector : private std::vector<T> {
  using std::vector<T>::begin;
  using std::vector<T>::end;
  using std::vector<T>::clear;
  void append(const T &value)
  {
    this->push_back(value);
  }
};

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
  const char *id;
};
struct wmMsgSubscribeKey {
  wmMsgSubscribeKey *next, *prev;
  ListBaseT<wmMsgSubscribeValueLink> values;
  wmMsg msg;
  const ID *about;
};
struct wmMsgTypeInfo {
  struct {
    uint (*hash_fn)(const void *);
    bool (*cmp_fn)(const void *, const void *);
    void *(*key_duplicate_fn)(const void *);
    void (*key_free_fn)(void *);
  } gset;
  void (*update_by_id)(wmMsgBus *, ID *, ID *);
  void (*remove_by_id)(wmMsgBus *, const ID *);
  void (*repr)(FILE *, const wmMsgSubscribeKey *);
};

struct GSet {
  bool (*cmp_fn)(const void *, const void *);
  std::vector<void *> keys;
};
struct wmMsgBus {
  GSet *messages_gset[WM_MSG_TYPE_NUM];
  ListBaseT<wmMsgSubscribeKey> messages;
  uint messages_tag_count;
};

static const wmMsg *wm_msg_subscribe_value_msg_cast(const wmMsgSubscribeKey *key)
{
  return &key->msg;
}

/* ---- the allocator ---- */

static bool g_reuse = false;

/* What freed memory looks like: every use of it ends here. */
static void tombstone_notify(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *)
{
  fail("a freed subscriber was notified");
}
static wmMsgSubscribeValueLink g_tombstone_link = {&g_tombstone_link, nullptr, {}};
static wmMsgSubscribeKey g_tombstone_key = {};
static std::vector<wmMsgSubscribeValueLink *> g_freed_links;
static std::vector<wmMsgSubscribeKey *> g_freed_keys;
static wmMsgBus *g_freed_bus = nullptr;

template<typename T> static T *take(std::vector<T *> &freed)
{
  if (!g_reuse || freed.empty()) {
    return new T{};
  }
  T *block = freed.back();
  freed.pop_back();
  return block;
}

template<typename T> static T *MEM_new_uninitialized(const char *);
template<> wmMsgSubscribeValueLink *MEM_new_uninitialized(const char *)
{
  return take(g_freed_links);
}
template<typename T> static T *MEM_new_zeroed(const char *)
{
  return new T{};
}
static void MEM_delete(wmMsgSubscribeValueLink *link)
{
  link->next = link->prev = &g_tombstone_link;
  link->params = {};
  link->params.notify = tombstone_notify;
  link->params.tag = true;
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

/* ---- the set of keys ---- */

static GSet *BLI_gset_new_ex(uint (*)(const void *),
                             bool (*cmp_fn)(const void *, const void *),
                             const char *,
                             uint)
{
  return new GSet{cmp_fn, {}};
}
static bool BLI_gset_ensure_p_ex(GSet *gset, const void *key, void ***r_key)
{
  for (void *&existing : gset->keys) {
    if (!gset->cmp_fn(existing, key)) {
      *r_key = &existing;
      return true;
    }
  }
  gset->keys.push_back(nullptr);
  *r_key = &gset->keys.back();
  return false;
}
static bool BLI_gset_remove(GSet *gset, void *key, void (*free_fn)(void *))
{
  for (size_t i = 0; i < gset->keys.size(); i++) {
    if (gset->keys[i] == key) {
      gset->keys.erase(gset->keys.begin() + i);
      if (free_fn) {
        free_fn(key);
      }
      return true;
    }
  }
  return false;
}
static void BLI_gset_free(GSet *gset, void (*free_fn)(void *))
{
  for (void *key : gset->keys) {
    free_fn(key);
  }
  delete gset;
}

/* ---- the one kind of message, after wm_message_bus_rna.cc ---- */

void wm_msg_subscribe_value_free(wmMsgSubscribeKey *msg_key, wmMsgSubscribeValueLink *msg_lnk);

static uint key_hash(const void *)
{
  return 0;
}
/* False when equal, as for any #GSet. */
static bool key_cmp(const void *a, const void *b)
{
  return static_cast<const wmMsgSubscribeKey *>(a)->about !=
         static_cast<const wmMsgSubscribeKey *>(b)->about;
}
static void *key_duplicate(const void *key_p)
{
  wmMsgSubscribeKey *key = take(g_freed_keys);
  *key = *static_cast<const wmMsgSubscribeKey *>(key_p);
  return key;
}
static void key_free(void *key_p)
{
  wmMsgSubscribeKey *key = static_cast<wmMsgSubscribeKey *>(key_p);
  while (wmMsgSubscribeValueLink *link = key->values.first()) {
    wm_msg_subscribe_value_free(key, link);
  }
  MEM_delete(key);
}
static void remove_by_id(wmMsgBus *mbus, const ID *id)
{
  wmMsgSubscribeKey *key_next;
  for (wmMsgSubscribeKey *key = mbus->messages.first(); key; key = key_next) {
    key_next = key->next;
    if (key->about != id) {
      continue;
    }
    while (wmMsgSubscribeValueLink *link = key->values.first()) {
      if (link->params.tag) {
        mbus->messages_tag_count -= 1;
      }
      wm_msg_subscribe_value_free(key, link);
    }
    BLI_remlink(&mbus->messages, key);
    BLI_gset_remove(mbus->messages_gset[key->msg.type], key, nullptr);
    key_free(key);
  }
}
void WM_msgtypeinfo_init_rna(wmMsgTypeInfo *info)
{
  info->gset = {key_hash, key_cmp, key_duplicate, key_free};
  info->remove_by_id = remove_by_id;
}
/* Not used by the cases. */
void WM_msgtypeinfo_init_static(wmMsgTypeInfo *info)
{
  info->gset = {key_hash, key_cmp, key_duplicate, key_free};
}
void WM_msgtypeinfo_init_remote_io(wmMsgTypeInfo *info)
{
  info->gset = {key_hash, key_cmp, key_duplicate, key_free};
}

}  // namespace blender

// PRODUCTION_FILE

/* ---- the cases ---- */

using namespace blender;

static wmMsgBus *g_mbus = nullptr;
static int g_calls[8];
static int g_owner[8];
/* Two watched properties. */
static ID g_p, g_q;

static wmMsgSubscribeKey key_for(const ID *about)
{
  wmMsgSubscribeKey key = {};
  key.msg.id = __func__;
  key.about = about;
  return key;
}

/* `bpy.msgbus.subscribe_rna` */
static void subscribe(const ID &about, int who, wmMsgNotifyFn notify)
{
  const wmMsgSubscribeKey key = key_for(&about);
  wmMsgSubscribeValue value = {};
  value.owner = &g_owner[who];
  value.notify = notify;
  WM_msg_subscribe_with_key(g_mbus, &key, &value);
}
/* `bpy.msgbus.clear_by_owner` */
static void clear(int who)
{
  WM_msgbus_clear_by_owner(g_mbus, &g_owner[who]);
}
/* `bpy.msgbus.publish_rna`, which writing the property does as well. */
static void publish(const ID &about)
{
  for (wmMsgSubscribeKey &key : g_mbus->messages) {
    if (key.about == &about) {
      WM_msg_publish_with_key(g_mbus, &key);
    }
  }
}
/* One pass of the main loop. */
static void dispatch()
{
  WM_msgbus_handle(g_mbus, nullptr);
}

/* Every callback starts here. The limit turns an endless dispatch into a failure. */
static int called(const wmMsgSubscribeValue *value)
{
  const int who = int(static_cast<int *>(value->owner) - g_owner);
  if (++g_calls[who] > 50) {
    fail("endless: subscriber " + std::to_string(who) + " was notified more than 50 times");
  }
  return who;
}
static void count(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  called(value);
}
/* The one-shot idiom: `bpy.msgbus.clear_by_owner(owner)` from the owner's own callback. */
static void remove_self(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  clear(called(value));
}
/* Clear and subscribe again, what a panel does to re-arm itself. */
static void rearm(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  const int who = called(value);
  clear(who);
  subscribe(g_p, who, rearm);
}
/* The same, and then it writes the property it watches. */
static void rearm_and_write(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  const int who = called(value);
  clear(who);
  subscribe(g_p, who, rearm_and_write);
  publish(g_p);
}
static void write_p(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  called(value);
  publish(g_p);
}
/* One-shot, and it corrects the value it was told about. */
static void remove_self_and_write(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  clear(called(value));
  publish(g_p);
}
static void move_to_q_and_write_q(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  const int who = called(value);
  clear(who);
  subscribe(g_q, who, count);
  publish(g_q);
}
static void remove_owner_3(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  called(value);
  clear(3);
}
/* The new subscriber gets the block of the removed one, which was still to be notified. */
static void replace_3_by_5(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  called(value);
  clear(3);
  subscribe(g_p, 5, count);
  publish(g_p);
}
static void remove_id_p(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  called(value);
  WM_msg_id_remove(g_mbus, &g_p);
}
/* A file load from a callback. */
static void destroy_bus(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  called(value);
  WM_msgbus_destroy(g_mbus);
}
/* A callback that resizes a window: the resize runs its own pass of the main loop. */
static void remove_self_and_dispatch(bContext *, wmMsgSubscribeKey *, wmMsgSubscribeValue *value)
{
  clear(called(value));
  dispatch();
}

static void expect(bool ok, const char *what)
{
  if (!ok) {
    std::string calls;
    for (const int n : g_calls) {
      calls += " " + std::to_string(n);
    }
    fail(std::string(what) + ", calls:" + calls);
  }
}
/* How often each of the first subscribers has been notified so far. */
static void expect_calls(const std::vector<int> &calls, const char *what)
{
  for (size_t i = 0; i < calls.size(); i++) {
    expect(g_calls[i] == calls[i], what);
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

static void run(const std::string &scenario)
{
  if (scenario == "plain") {
    subscribe(g_p, 0, count);
    subscribe(g_p, 1, count);
    subscribe(g_q, 2, count);
    publish(g_p);
    publish(g_q);
    dispatch();
    expect_calls({1, 1, 1}, "each subscriber once");
    dispatch();
    expect_calls({1, 1, 1}, "nothing on a second pass");
  }
  else if (scenario == "remove_self") {
    subscribe(g_p, 0, count);
    subscribe(g_p, 1, remove_self);
    subscribe(g_p, 2, count);
    subscribe(g_q, 3, count);
    publish(g_p);
    publish(g_q);
    dispatch();
    expect_calls({1, 1, 1, 1}, "each subscriber once");
    publish(g_p);
    dispatch();
    expect_calls({2, 1, 2, 1}, "the remover is gone");
  }
  else if (scenario == "remove_self_last_of_key") {
    /* The key goes with its only subscriber. */
    subscribe(g_p, 0, remove_self);
    subscribe(g_q, 1, count);
    publish(g_p);
    publish(g_q);
    dispatch();
    expect(g_freed_keys.size() == 1 && g_mbus->messages.first()->about == &g_q,
           "the empty key was freed");
    expect_calls({1, 1}, "the next key was still notified");
  }
  else if (scenario == "remove_other") {
    subscribe(g_p, 0, remove_owner_3);
    subscribe(g_p, 3, count);
    subscribe(g_q, 3, count);
    subscribe(g_q, 1, count);
    publish(g_p);
    publish(g_q);
    dispatch();
    expect_calls({1, 1, 0, 0}, "removed ones never, the rest once");
  }
  else if (scenario == "remove_id") {
    /* Deleting an ID frees every subscriber to it, the running one included. */
    subscribe(g_p, 0, count);
    subscribe(g_p, 1, remove_id_p);
    subscribe(g_p, 2, count);
    subscribe(g_q, 3, count);
    publish(g_p);
    publish(g_q);
    dispatch();
    expect_calls({1, 1, 0, 1}, "removed ones never, the rest once");
  }
  else if (scenario == "replace_other") {
    subscribe(g_p, 0, replace_3_by_5);
    subscribe(g_p, 3, count);
    subscribe(g_p, 1, count);
    publish(g_p);
    dispatch();
    expect_calls({1, 1, 0, 0, 0, 0},
                 "the new one is not notified in the place of the removed one");
    publish(g_p);
    dispatch();
    expect(g_calls[1] == 2, "the one after it still works");
  }
  else if (scenario == "rearm") {
    subscribe(g_p, 0, rearm);
    subscribe(g_p, 1, count);
    publish(g_p);
    dispatch();
    expect_calls({1, 1}, "once each, the new subscription waits");
    publish(g_p);
    dispatch();
    expect_calls({2, 2}, "the new subscription works");
  }
  else if (scenario == "write_own_property" || scenario == "rearm_and_write") {
    /* Subscribing again changes nothing for a callback that writes the property it watches: the
     * first of the two is upstream's behaviour, the second must match it. */
    subscribe(g_p, 0, count);
    subscribe(g_p, 1, scenario == "rearm_and_write" ? rearm_and_write : write_p);
    subscribe(g_p, 2, count);
    publish(g_p);
    dispatch();
    expect_calls({1, 1, 1}, "each subscriber once");
    dispatch();
    dispatch();
    expect_calls({1, 1, 1}, "its own write does not run it again on the next passes");
    publish(g_p);
    dispatch();
    expect_calls({2, 2, 2}, "a write from outside reaches everyone, once");
  }
  else if (scenario == "rearm_and_write_alone") {
    /* No other subscriber keeps the key: it is freed and made again every time. */
    subscribe(g_p, 0, rearm_and_write);
    for (int i = 1; i <= 3; i++) {
      publish(g_p);
      dispatch();
      dispatch();
      expect(g_calls[0] == i, "once per write from outside");
    }
  }
  else if (scenario == "two_rearm_and_write") {
    subscribe(g_p, 0, rearm_and_write);
    subscribe(g_p, 1, rearm_and_write);
    for (int i = 1; i <= 3; i++) {
      publish(g_p);
      dispatch();
      dispatch();
      expect_calls({i, i}, "each once per write from outside, they do not set each other off");
    }
  }
  else if (scenario == "move_and_write") {
    subscribe(g_p, 0, move_to_q_and_write_q);
    subscribe(g_q, 1, count);
    publish(g_p);
    dispatch();
    expect_calls({1, 1}, "the old subscriber to q hears the write, the new one waits");
    publish(g_q);
    dispatch();
    expect_calls({2, 2}, "the new subscription works");
  }
  else if (scenario == "remove_self_and_write") {
    /* The first subscriber was told before the write, and is alone afterwards. */
    subscribe(g_p, 0, count);
    subscribe(g_p, 1, remove_self_and_write);
    publish(g_p);
    dispatch();
    expect_calls({1, 1}, "each subscriber once");
    for (int i = 2; i <= 4; i++) {
      publish(g_p);
      dispatch();
      dispatch();
      expect_calls({i, 1}, "the one that is left hears of every write");
    }
  }
  else if (scenario == "clear_tagged") {
    /* One that is still tagged goes away: the next write must not be taken for nothing to do. */
    subscribe(g_p, 0, count);
    subscribe(g_p, 1, remove_self_and_write);
    subscribe(g_q, 2, count);
    publish(g_p);
    dispatch();
    clear(0);
    publish(g_q);
    dispatch();
    expect_calls({1, 1, 1}, "the write to q was heard");
  }
  else if (scenario == "rearm_then_written_by_other") {
    /* The one that subscribed again is treated like one that stayed and was already notified:
     * it hears of the later write with the next dispatch, as in upstream. */
    subscribe(g_p, 0, rearm);
    subscribe(g_p, 1, write_p);
    subscribe(g_q, 2, count);
    publish(g_p);
    dispatch();
    expect_calls({1, 1, 0}, "each subscriber once");
    publish(g_q);
    dispatch();
    expect_calls({2, 1, 1}, "the later write was not lost");
  }
  else if (scenario == "destroy" || scenario == "nested_destroy") {
    subscribe(g_p, 0, count);
    if (scenario == "nested_destroy") {
      subscribe(g_p, 4, remove_self_and_dispatch);
    }
    subscribe(g_p, 1, destroy_bus);
    subscribe(g_p, 2, count);
    subscribe(g_q, 3, count);
    publish(g_p);
    publish(g_q);
    dispatch();
    expect(g_freed_bus == g_mbus, "the bus was destroyed");
    expect(g_mbus->messages_tag_count == 12345, "the freed bus was not written to");
    expect_calls({1, 1, 0, 0}, "dispatch stopped with the bus");
    g_mbus = WM_msgbus_create();
    std::memset(g_calls, 0, sizeof(g_calls));
    subscribe(g_p, 0, rearm);
    publish(g_p);
    dispatch();
    expect_calls({1}, "the next bus works");
  }
  else if (scenario == "nested") {
    subscribe(g_p, 0, count);
    subscribe(g_p, 1, remove_self_and_dispatch);
    subscribe(g_p, 2, remove_self);
    subscribe(g_p, 3, count);
    subscribe(g_q, 4, count);
    publish(g_p);
    publish(g_q);
    dispatch();
    expect_calls({1, 1, 1, 1, 1}, "each once, in the inner dispatch or in the outer one");
  }
  else {
    fail("unknown scenario");
  }
}

int main(int argc, char **argv)
{
  if (argc != 3) {
    fail("usage: scenario strict|reuse");
  }
  g_reuse = std::string(argv[2]) == "reuse";
  g_tombstone_key.next = &g_tombstone_key;
  g_tombstone_key.values.first_ = g_tombstone_key.values.last_ = &g_tombstone_link;
  g_tombstone_link.params.notify = tombstone_notify;
  g_tombstone_link.params.tag = true;
  WM_msgbus_types_init();
  g_mbus = WM_msgbus_create();

  run(argv[1]);

  expect(g_mbus->messages_tag_count == 0, "nothing left to notify");
  expect(g_failed_asserts == 0, "an assert failed");
  expect_freed_untouched();
  printf("PASS %s %s\n", argv[1], argv[2]);
  return 0;
}
