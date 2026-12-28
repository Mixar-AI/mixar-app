/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Only operations which bind their own node, original, copy, driver,
 * modifier or the displayed Scene may leave the stock builder together.
 * Collections, simulation caches and light linking have separate lifetimes. */
static bool transferable(const IDNode &node, const Snapshot &s)
{
  ID *id = node.id_orig;
  if (id->lib || id->override_library || s.instances.contains(id))
    return false;
  if (node.id_type != ID_OB)
    return ELEM(node.id_type, ID_ME, ID_MA, ID_IM, ID_NT, ID_AC, ID_KE, ID_LA, ID_TE);
  const Object &ob = *id_cast<Object *>(id);
  return ELEM(ob.type, OB_EMPTY, OB_MESH, OB_LAMP) && !ob.pose && !ob.instance_collection &&
         !ob.light_linking && !ob.rigidbody_object && !ob.rigidbody_constraint &&
         ob.particlesystem.is_empty() && !ob.soft && !ob.pd;
}

const char *seal(Depsgraph &probe, Snapshot &s)
{
  deg_graph_detect_cycles(&probe);
  Set<uint32_t> seen;
  for (IDNode *node : probe.id_nodes) {
    if (s.expired())
      return "budget";
    Shape &shape = s.find(node->id_orig)->shape;
    if (!shape.uid || !seen.add(shape.uid))
      return "opaque_uid";
    seal_shading(shape);
    if (shape.kind == Kind::Opaque && ELEM(node->id_type, ID_MA, ID_NT, ID_IM))
      ++s.sealed_shading;
    if (shape.locked && shape.kind == Kind::Object && !s.stacks.contains(node->id_orig) &&
        !s.instances.contains(node->id_orig))
    {
      shape.kind = Kind::Opaque;
      shape.locked = false;
      shape.data = shape.parent = nullptr;
      shape.count = 0;
      shape.visible = true;
    }
    if (shape.locked && shape.kind == Kind::Mesh && !shape.data && shape.mesh_user) {
      shape.kind = Kind::Opaque;
      shape.locked = shape.mesh_user = false;
    }
    shape.unit = shape.kind == Kind::Opaque && !shape.locked && transferable(*node, s);
    /* Retirement transfers no callback or COW shell. Even a linked owner or
     * a flat stack reached indirectly may leave as a whole. Surviving users,
     * live cache references and cross-cut cycles still veto the cut. */
    shape.retire = !shape.variable() &&
                   ELEM(node->id_type, ID_OB, ID_ME, ID_MA, ID_NT, ID_AC, ID_LA, ID_KE,
                        ID_TE, ID_IM, ID_CU_LEGACY, ID_CA);
    OwnerRecord &owner = s.records.lookup_or_add_default(node->id_orig);
    if (const char *error = describe(probe, *node, {owner.metadata}, s)) {
      s.blame(node->id_orig);
      return error;
    }
  }

  Certificate &certificate = s.certificate;
  certificate.operations.reserve(probe.operations.size());
  Map<Node *, const OperationKeyRecord *> keys;
  keys.reserve(probe.operations.size() + 1);
  keys.add_new(probe.time_source, &certificate.time.key);
  for (OperationNode *op : probe.operations) {
    if (s.expired())
      return "budget";
    ComponentNode &component = *op->owner;
    IDNode &owner = *component.owner;
    OperationRecord &record = certificate.operations.emplace_back(OperationRecord{
        {owner.id_orig_session_uid, int(component.type), component.name,
         int(op->opcode), op->name, op->name_tag},
        int(op->flag), component.get_entry_operation() == op,
        component.get_exit_operation() == op, op->is_noop(), {}});
    if (!keys.add(op, &record.key))
      return "opaque_operations";
    s.records.lookup(owner.id_orig).operations.push_back(&record);
  }
  auto record = certificate.operations.begin();
  for (OperationNode *op : probe.operations) {
    if (s.expired())
      return "budget";
    record->edges.reserve(op->inlinks.size() + op->outlinks.size());
    for (bool incoming : {true, false}) {
      for (Relation *edge : incoming ? op->inlinks : op->outlinks) {
        const auto *key = keys.lookup_default(incoming ? edge->from : edge->to, nullptr);
        if (!key)
          return "opaque_endpoint";
        const auto &label = *certificate.labels.emplace(edge->name).first;
        record->edges.push_back({key, label, edge->flag, incoming});
      }
    }
    ++record;
  }
  if (probe.time_source) {
    for (Relation *edge : probe.time_source->outlinks) {
      const auto *key = keys.lookup_default(edge->to, nullptr);
      if (!key)
        return "opaque_endpoint";
      const auto &label = *certificate.labels.emplace(edge->name).first;
      certificate.time.edges.push_back({key, label, edge->flag, false});
    }
  }
  for (OwnerRecord &owner : s.records.values())
    if (!owner.canonicalize())
      return "opaque_key";
  return nullptr;
}
