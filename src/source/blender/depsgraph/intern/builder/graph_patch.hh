/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "graph_patch_diff.hh"
#include "graph_patch_certificate.hh"

#include "BLI_map.hh"
#include "BLI_set.hh"
#include "BLI_time.hh"
#include "BLI_vector.hh"
#include "intern/depsgraph.hh"
#include <string>

namespace blender {
struct AnimData;
struct FCurve;
struct Key;
struct ID;
struct Object;
struct LayerCollection;
struct IDProperty;
struct Main;
struct ViewLayer;
namespace deg {
struct Depsgraph;
struct IDNode;
struct ComponentNode;
struct OperationNode;
struct Relation;

enum PatchIDFlag : uint8_t {
  PATCH_EXPANDED = 1,
  PATCH_LINKS_CLEAN = 2,
  PATCH_FINALIZE = 4,
};
void finalize_patch_ids(Main *bmain, Depsgraph *graph, Span<uint8_t> expanded);

namespace patch {

struct History {
  Limit limit;
  Window window;
  const char *reason = nullptr;
  ViewLayer *layer = nullptr;
  const ID *watch = nullptr;
  std::string name;
  uint64_t signature = 0;
  int timeout_cooldown = 0;
};

struct Row {
  ID *id;
  Shape shape;
  IDNode *node = nullptr;
  OperationNode *flags = nullptr;
  int base = -1, old_base = -1;
  int unresolved = 0;
  bool layer_member = false, rebuilding = false;
  bool checking = false, checked = false, instances_collection = false, no_adt = false;
  int retained_index = -1;
  CopyState copy = CopyState::Invalid;
  /* Never inspect original DNA through a retired base. */
  uint8_t opaque_inputs = 0;
  uint16_t first_modifier = 0;
};

struct StackInputs {
  ID *group = nullptr;
  bool stock_group = false;
  Vector<Object *> targets;
  int modifier_count = 0, before_data = 0;
};

struct Binding {
  ID *id;
  FCurve *curve;
  int index;
  OperationNode *op = nullptr;
};

struct DynamicVisibility {
  Vector<IDNode *> changed;
  bool armed = false, verify = false, trace = false;
  /* A successful static solve can be reused until a callback changes a seed. */
  bool build_inputs = true, certified = false;
};
bool verify_visibility(Depsgraph &g);
bool flush_dynamic_visibility(Depsgraph &g);

/* A flat call omitted by the probe precedes the next stock output at offset.
 * The same mesh can occur once per slot per object, including parallel edges. */
struct OwnerVisit {
  ID *source, *target, *user;
  int offset;
  bool operator==(const OwnerVisit &) const = default;
};

struct Snapshot {
  DynamicVisibility dynamic;
  std::unique_ptr<Depsgraph> probe;
  Map<ID *, StackInputs> inputs;
  /* The first entry is the instance collection. Remaining entries are the
   * exact ordered, recursively visible operands from Blender's cache. */
  Map<ID *, Vector<ID *>> instances;
  Map<ID *, uint32_t> demands;
  double audit_wait_ms = 0;
  int64_t checked_copies = 0;
  double retire_ms = 0, restore_ms = 0, finalize_ms = 0, residual_ms = 0;
  double deadline = 0, cow_ms = 0, build_ms = 0;
  const ID *blocker = nullptr;
  ID *first_complex = nullptr;
  void blame(const ID *id)
  {
    blocker = id;
    culprit = id->name;
  }
  bool expired() const
  {
    return deadline && BLI_time_now_seconds() >= deadline;
  }
  Map<ID *, std::string> stacks, links;
  Set<IDProperty *> flat_properties;
  Vector<std::pair<ID *, ID *>> children, extra_deep;
  Vector<std::pair<ID *, ID *>> hierarchy;
  int64_t operations = 0;
  ViewLayer *layer = nullptr;
  std::string layer_name;
  const char *mismatch = "-";
  Vector<Row> rows;
  Index index;
  Vector<ID *> slots;
  Vector<ID *> bases;
  Vector<int> residual_bases, member_rows, base_rows;
  Vector<std::pair<ID *, ID *>> memberships;
  /* Stock layer traversal, including destinations also reached indirectly. */
  Vector<std::pair<ID *, ID *>> layer_order;
  Vector<OwnerVisit> visits;
  Map<ID *, OwnerRecord> records;
  Certificate certificate;
  std::string culprit;
  Vector<Binding> bindings;
  Vector<std::pair<ID *, ID *>> protected_links;
  Set<ID *> animated_stacks;
  int sealed_shading = 0, stock_group_users = 0;
  struct BuildVisibility {
    ComponentNode *component;
    bool actual, possible;
  };
  Vector<BuildVisibility> visibility;
  void reset(int capacity)
  {
    blocker = first_complex = nullptr;
    mismatch = "-";
    inputs.clear_and_keep_capacity();
    instances.clear_and_keep_capacity();
    demands.clear_and_keep_capacity();
    stacks.clear_and_keep_capacity();
    links.clear_and_keep_capacity();
    flat_properties.clear_and_keep_capacity();
    children.clear();
    extra_deep.clear();
    hierarchy.clear();
    rows.clear();
    rows.reserve(capacity);
    slots.clear();
    bases.clear();
    member_rows.clear();
    base_rows.clear();
    residual_bases.clear();
    memberships.clear();
    layer_order.clear();
    visits.clear();
    records.clear();
    bindings.clear();
    protected_links.clear();
    animated_stacks.clear_and_keep_capacity();
    sealed_shading = stock_group_users = 0;
    visibility.clear();
    dynamic.changed.clear();
    dynamic.armed = dynamic.certified = false;
    dynamic.build_inputs = true;
    certificate.clear();
    culprit.clear();
    index.reset(capacity);
  }

  Row *find(const ID *id)
  {
    const int i = index.find(id);
    return i < 0 ? nullptr : &rows[i];
  }
};

enum class LinkKind { Member, Geometry, Hierarchy };
struct CollectionLink {
  Row *source, *target;
  LinkKind kind;
  mutable Relation *edge = nullptr;
};

struct OrderedEdge {
  Relation *live = nullptr;
  const CollectionLink *link = nullptr;
};
struct LayerSequence {
  Row *row;
  bool incoming;
  Vector<OrderedEdge> edges;
};
struct Plan {
  const Row *culprit = nullptr;
  Vector<const Row *> removed;
  Vector<Row *> added;
  Vector<Relation *> extra_edges;
  Set<OperationNode *> retained_shading;
  Set<Relation *> departing_geometry, departing_memberships;
  Vector<const Row *> membership_changes;
  Vector<CollectionLink> links;
  Vector<LayerSequence> sequences;
  bool order_bases = false;
  OperationNode *view = nullptr;
  mutable Vector<Relation *> view_slots;
  struct Owners {
    Row *source;
    Vector<OwnerVisit> visits;
    int projected_size = -1;
  };
  Vector<Owners> owners;
  Map<ID *, int> owner_indices;
  Vector<OperationNode *> reorder;
  struct Fanout {
    Node *live;
    Vector<Relation *> order;
  };
  Vector<Fanout> fanouts;
  bool reorder_time = false;
  Vector<ID *> retained_inputs;
  Set<uint32_t> arriving, departing;
  Map<Node *, Node *> boundary;
  Vector<OperationNode *> incoming_ops;
  bool refresh_visibility = false;
  int replacements = 0;
  int mode_changes = 0;
  bool empty() const
  {
    return !order_bases && owners.is_empty() && sequences.is_empty() &&
           fanouts.is_empty() && added.is_empty() && removed.is_empty() && links.is_empty() &&
           extra_edges.is_empty();
  }
};

const char *plan_collections(Snapshot &old, Snapshot &now, Plan &plan);
const char *plan_layer_order(Snapshot &old, Snapshot &now, Plan &plan);
void publish_layer_order(const Plan &plan);
const char *plan_owners(Snapshot &old, Snapshot &now, Plan &plan);
void publish_owners(const Plan &plan);
void add_memberships(Depsgraph &g, const Plan &plan);
void add_collection_geometry(Depsgraph &g, const Plan &plan);
bool animation(const AnimData *adt);
bool has_links(IDProperty *properties);
bool resolve_drivers(Snapshot &s);
void rebind_drivers(Snapshot &s);
void exchange_physics(Depsgraph &a, Depsgraph &b);
bool same_physics(const Depsgraph &a, const Depsgraph &b);
bool local_stack(Object &ob, Snapshot &s);
bool local_key(Key &key, Snapshot &s, std::string &channels);
bool stack_changes(Snapshot &old, Snapshot &now, Plan &plan);
const char *property_changes(Snapshot &old, Snapshot &now);
const char *memberships(Snapshot &s);
const char *opaque_difference(Snapshot &old, Snapshot &now, Plan &plan);
const char *prepare_units(Depsgraph &graph, Snapshot &now, Plan &plan);
void finish_append(Depsgraph &g, const Plan &plan);
bool independent_output(const Relation &edge, const Snapshot &s);
void refresh_unit_visibility(Depsgraph &graph, Snapshot &now, const Plan &plan);
void install_units(Depsgraph &graph, Snapshot &now, const Plan &plan);
const char *check_probe(Depsgraph &graph, Snapshot &s);
const char *seal(Depsgraph &probe, Snapshot &s);
const char *capture_with_audit(Depsgraph &graph, Snapshot &snapshot);
void reset_operations(Depsgraph &graph, bool removing);
void restore_metadata(Snapshot &snapshot);
const char *capture(Depsgraph &graph, Snapshot &snapshot);
const char *attach(Depsgraph &graph, Snapshot &snapshot);
const char *preflight(Depsgraph &graph);
const char *prepare(Depsgraph &graph, Snapshot &snapshot, Plan &plan);
bool update(Depsgraph &graph);
const char *compare_adjacency(Depsgraph &g,
                              const Depsgraph &ref,
                              const Snapshot &s,
                              const Map<const Node *, const Node *> &mapping,
                              ID *&bad);
bool same_callback(const OperationNode &a,
                   const OperationNode &b,
                   const Depsgraph &live,
                   const Depsgraph &reference,
                   int base);
bool verify(Depsgraph &graph, Snapshot &snapshot, const Plan &plan, double &patch_ms);
void apply(Depsgraph &graph, Snapshot &snapshot, const Plan &plan);

}  // namespace patch
}  // namespace deg
}  // namespace blender
