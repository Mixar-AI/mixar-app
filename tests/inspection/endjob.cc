/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include <cassert>
#include <initializer_list>

/* Exercise the real end callback with observable editor and graph calls. */
enum { R_NO_FRAME_UPDATE = 1, NC_SCENE = 2, ND_RENDER_RESULT = 4, NC_NODE = 8,
       NA_EDITED = 16, ID_RECALC_COMPOSITOR = 32 };
struct {
  bool is_rendering;
} G;
struct Main {
  struct {
    bool first_ = true;
    bool first() { return first_; }
  } wm;
} database, *G_MAIN = &database;
struct Scene {
  struct {
    int scemode = 0;
  } r;
  int id, view_layers;
};
struct RenderJob {
  Main *main = G_MAIN;
  Scene *scene;
  bool anim = false, area = false, single_layer = true;
  bool inspection, interface_locked, cleaned_viewports;
  int re = 0, view_layer = 0;
};
struct {
  int displays, resumes, unlocks, visible, frames, trees, layers, compositor, results, nodes;
} calls;
struct Depsgraph {} graph;
void RE_display_free(int) { calls.displays++; }
void BKE_main_free(Main *) { assert(false); }
int BLI_findindex(int *, int) { return 0; }
Depsgraph *BKE_scene_get_depsgraph(Scene *, int) { return &graph; }
void ED_update_for_newframe(Main *, Depsgraph *) { calls.frames++; }
void BKE_ntree_update_tag_id_changed(Main *, int *) { calls.layers++; }
void BKE_ntree_update(Main &) { calls.trees++; }
void render_image_restore_scene_and_layer(RenderJob *) { assert(false); }
void WM_main_add_notifier(int type, void *)
{
  if (type == (NC_NODE | NA_EDITED)) {
    calls.nodes++;
  }
  else {
    assert(type == (NC_SCENE | ND_RENDER_RESULT));
    calls.results++;
  }
}
void DEG_id_tag_update(int *, int flag)
{
  assert(flag == ID_RECALC_COMPOSITOR);
  calls.compositor++;
}
void WM_locked_interface_set(bool, bool lock) { assert(!lock); calls.unlocks++; }
void DEG_tag_on_visible_update(Main *, bool) { calls.visible++; }
void ED_render_view3d_auto_pause(Main *, bool pause) { assert(!pause); calls.resumes++; }

#include "inspection.inc"

int main()
{
  for (bool inspection : {false, true}) {
    for (bool locked : {false, true}) {
      calls = {};
      G.is_rendering = true;
      Scene scene{};
      RenderJob job{};
      job.scene = &scene;
      job.inspection = inspection;
      job.interface_locked = locked;
      job.cleaned_viewports = locked && !inspection;
      render_endjob(&job);
      assert(!G.is_rendering && calls.displays == 1 && calls.resumes == 1);
      assert(calls.unlocks == locked && calls.visible == job.cleaned_viewports);
      assert(calls.frames == 0);
      assert(calls.layers == !inspection && calls.trees == !inspection && calls.nodes == !inspection);
      assert(calls.results == !inspection && calls.compositor == !inspection);
    }
  }
}
