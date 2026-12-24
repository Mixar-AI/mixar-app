/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* An unscoped BASE_FLAGS tag may also describe a collection change. A resync may
 * have replaced or reordered bases. Accept only the exact existing correspondence. */
bool same_collections(Depsgraph *graph,
                      const Layer &layer,
                      const LayerCollection *original,
                      const LayerCollection *evaluated)
{
  for (; original && evaluated; original = original->next, evaluated = evaluated->next) {
    if (original->flag != evaluated->flag || original->runtime_flag != evaluated->runtime_flag ||
        original->local_collections_bits != evaluated->local_collections_bits ||
        (layer.original->active_collection == original) !=
            (layer.evaluated->active_collection == evaluated))
    {
      return false;
    }
    if (!original->collection) {
      return false;
    }
    const Collection *expected = original->collection == graph->scene->master_collection ?
                                     graph->scene_cow->master_collection :
                                     reinterpret_cast<Collection *>(
                                         graph->get_cow_id(&original->collection->id));
    if (expected != evaluated->collection ||
        !same_collections(graph,
                          layer,
                          original->layer_collections.first(),
                          evaluated->layer_collections.first()))
    {
      return false;
    }
  }
  return !original && !evaluated;
}

bool diff_layer(Depsgraph *graph, Layer &layer)
{
  if (!layer.bound || layer.original != graph->view_layer ||
      !evaluated_bindings_valid(graph, layer) || !graph->scene->view_layers.is_single() ||
      layer.runtime != graph->view_layer->runtime ||
      layer.original->flag != layer.evaluated->flag ||
      !STREQ(layer.original->name, layer.evaluated->name) ||
      !same_collections(graph,
                        layer,
                        layer.original->layer_collections.first(),
                        layer.evaluated->layer_collections.first()))
  {
    return false;
  }
  layer.changes.clear();
  Cursor cursor{&layer};
  Base *old = layer.evaluated->object_bases.first();
  for (Base &base : layer.original->object_bases) {
    if (!old || old->base_orig != &base) {
      return false;
    }
    const ID *original = &base.object->id;
    const Binding *row = cursor.next(original);
    IDNode *node = row ? row->node : graph->find_id_node(original);
    if (!node || node->mixar_base != old || node->id_cow != reinterpret_cast<ID *>(old->object)) {
      return false;
    }
    /* Select More/Less also writes OB_DONE. Preserve the sync callback even
     * when selection itself did not change for this object. */
    if (!same_inputs(*old, base) || base.object->mode != OB_MODE_OBJECT ||
        old->object->flag != base.object->flag || old->object->base_flag != base.flag ||
        base.object->base_flag != base.flag)
    {
      layer.changes.push_back(&base);
    }
    old = old->next;
  }
  if (old) {
    return false;
  }
  layer.generation = generation(layer.original);
  layer.unknown = false;
  return true;
}
