/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

static Row snapshot_row(Object &ob, bool history)
{
  Row row{};
  row.uid = ob.id.session_uid;
  row.type = int(ob.type);
  row.slots = ob.totcol;
  std::copy_n(ob.loc, 3, row.transform.begin());
  std::copy_n(ob.rot, 3, row.transform.begin() + 3);
  std::copy_n(ob.scale, 3, row.transform.begin() + 6);
  if (history) {
    row.detail = !ob.modifiers.is_empty() || (ob.mode & OB_MODE_EDIT);
    if (ob.type == OB_MESH && ob.data) {
      row.mesh = counts(*reinterpret_cast<Mesh *>(ob.data));
    }
  }
  else {
    row.detail = needs_animation(ob);
  }
  return row;
}

template<typename Emit> static void history_materials(Object &ob, Emit emit)
{
  /* BKE_object_material_get can write ob.totcol on stale linked slots. Read only. */
  const short *length = ob.totcol && ob.data ? BKE_object_material_len_p(&ob) : nullptr;
  Material ***slots = length ? BKE_object_material_array_p(&ob) : nullptr;
  for (int i = 0; length && i < std::min(int(*length), ob.totcol); i++) {
    Material **array = ob.matbits && ob.matbits[i] ? ob.mat : (slots ? *slots : nullptr);
    Material *mat = array ? array[i] : nullptr;
    if (mat && (ob.type != OB_GREASE_PENCIL || mat->gp_style)) {
      emit(mat);
    }
  }
}

static void record_material(Snapshot &state, Material *mat)
{
  const int n = state.node_counts.lookup_or_add_cb(mat->id.session_uid, [&]() {
    return mat->nodetree ? mat->nodetree->nodes.count() : 0;
  });
  state.materials.add_overwrite(mat->id.name + 2, n);
}

static void capture(Object &ob, Snapshot &state, PyObject *details, const bool history)
{
  Row row = snapshot_row(ob, history);
  if (history) {
    history_materials(ob, [&](Material *mat) { record_material(state, mat); });
  }
  if (state.ordered) {
    if (row.detail && !append_id(details, ob.id)) {
      return;
    }
    state.linear.emplace_back(ob.id.name + 2, row);
    return;
  }
  const std::string name(ob.id.name + 2);
  if (row.detail || state.rows.contains(name)) {
    /* Last same-name ID wins, including when it has no detail. */
    if (!append_id(details, ob.id)) {
      return;
    }
    row.detail = true;
  }
  state.rows.add_overwrite(name, row);
}

