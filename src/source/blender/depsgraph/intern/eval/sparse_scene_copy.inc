/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Run the ordinary free/copy/remap on the actual evaluated ID. Only the lists
 * which Blender would discard or which we can transfer are absent from the
 * temporary source. Never detach anything in Main, even briefly. */
void sparse::refresh_scene(Depsgraph *graph, const IDNode *scene)
{
  auto &binding = graph->time_source->layer;
  Scene input = dna::shallow_copy(*graph->scene);
  /* Scene copy duplicates these with MEM_dupalloc, so even our temporary
   * headers must be allocated by Blender's guarded allocator. */
  BLI_duplicatelist(&input.view_layers, &graph->scene->view_layers);
  for (ViewLayer &header : input.view_layers) {
    header.object_bases.clear_no_delete();
    header.basact = nullptr;
  }

  RuntimeBackup backup(graph);
  backup.init_from_id(scene->id_cow);
  ViewLayer &old = *binding.evaluated;
  const ListBaseT<Base> bases = old.object_bases;
  old.object_bases.clear_no_delete();
  old.basact = nullptr;
  /* The runtime owns only the object-to-base hash and the indexed array. Keep
   * both with their bases. The normal free routine needs a non-null runtime. */
  ViewLayerRuntime *runtime = old.runtime;
  old.runtime = MEM_new<ViewLayerRuntime>(__func__);
  deg_free_eval_copy_datablock(scene->id_cow);
  deg_expand_eval_copy_datablock(graph, scene, &input);
  input.view_layers.free_no_destruct();
  binding.evaluated = graph->scene_cow->view_layers.first();
  ViewLayer &fresh = *binding.evaluated;
  BLI_assert(fresh.object_bases.is_empty());
  fresh.object_bases = bases;
  MEM_delete(fresh.runtime);
  fresh.runtime = runtime;
  backup.restore_to_id(scene->id_cow);
}
