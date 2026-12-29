/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Included in draw_context.cc inside namespace blender. */
namespace draw_retain {

static Reason prepare(DRWContext &ctx, Key &key)
{
  if (mode() == Mode::Off) {
    return Reason::Disabled;
  }
  if (!BLI_thread_is_main() || ctx.mode != DRWContext::VIEWPORT || !ctx.evil_C || !ctx.viewport ||
      !ctx.region || !ctx.rv3d || !ctx.v3d ||
      ctx.viewport != WM_draw_region_get_bound_viewport(ctx.region) ||
      ctx.region->regiontype != RGN_TYPE_WINDOW || G.is_rendering)
  {
    return Reason::Context;
  }
  DRWViewData &data = *ctx.view_data_active;
  int enabled = 0;
  data.foreach_enabled_engine([&](DrawEngine &) { ++enabled; });
  if (enabled != 2 || !data.workbench.instance || !data.workbench.instance->used ||
      !data.overlay.instance || !data.overlay.instance->used || ctx.v3d->shading.type != OB_SOLID)
  {
    return Reason::Engine;
  }
  if (ctx.object_mode != OB_MODE_OBJECT || ctx.is_painting() || ctx.is_playback() || G.moving ||
      !ed::object::mode_transfer_overlay_current_state().is_empty())
  {
    return Reason::Mode;
  }

  Depsgraph *graph = ctx.depsgraph;
  key.graph = graph;
  key.evaluation = DEG_get_update_count(graph);
  if (!key.evaluation || !DEG_is_active(graph) || DEG_is_evaluating(graph) ||
      !DEG_is_fully_evaluated(graph) || DEG_get_mode(graph) != DAG_EVAL_VIEWPORT ||
      DEG_get_bmain(graph) != G_MAIN || !BKE_view_layer_is_synced(*ctx.view_layer) ||
      !BKE_view_layer_is_synced(*DEG_get_input_view_layer(graph)))
  {
    return Reason::Graph;
  }

  const View3D &v = *ctx.v3d;
  const RegionView3D &rv = *ctx.rv3d;
  const Scene &scene = *ctx.scene;
  if (!ELEM(rv.persp, RV3D_PERSP, RV3D_ORTHO) || rv.localvd || v.localvd ||
      (v.flag & (V3D_LOCAL_COLLECTIONS | V3D_XR_SESSION_MIRROR | V3D_XR_SESSION_SURFACE)) ||
      (v.flag2 & V3D_RENDER_BORDER) || (rv.rflag & RV3D_CLIPPING) || rv.clipbb ||
      (scene.r.mode & R_BORDER) || (scene.r.scemode & R_MULTIVIEW) || v.debug_flag ||
      !v.viewer_path.path.is_empty() || scene.set || scene.clip)
  {
    return Reason::View;
  }
  if (!ELEM(v.shading.color_type,
            V3D_SHADING_MATERIAL_COLOR,
            V3D_SHADING_OBJECT_COLOR,
            V3D_SHADING_RANDOM_COLOR,
            V3D_SHADING_VERTEX_COLOR,
            V3D_SHADING_SINGLE_COLOR) ||
      !ELEM(v.shading.light, V3D_LIGHTING_FLAT, V3D_LIGHTING_STUDIO, V3D_LIGHTING_MATCAP) ||
      (v.shading.flag & (V3D_SHADING_SHADOW | V3D_SHADING_DEPTH_OF_FIELD | V3D_SHADING_XRAY)))
  {
    return Reason::Shading;
  }
  /* A finished TAA sync skips Workbench object_sync entirely. Never let it
   * become the source of the first moving frame. */
  if (!workbench::retain_has_surfaces(*data.workbench.instance)) {
    return Reason::Finished;
  }

  const Scene &input = *DEG_get_input_scene(graph);
  const bTheme *theme = ui::theme::theme_get();
  if (!theme) {
    return Reason::Settings;
  }
  key.settings.reserve(sizeof(v) + sizeof(*theme) + sizeof(scene.display) + 1024);
  /* All persistent View3D fields including both complete settings structs.
   * Exclude timing/stats in runtime, and the region's changing projection. */
  key.bytes(&v, offsetof(View3D, runtime));
  const char *working_space = IMB_colormanagement_working_space_get();
  key.bytes(working_space, std::strlen(working_space) + 1);
  key.add(ctx.viewport,
          ctx.region,
          ctx.rv3d,
          ctx.v3d,
          GPU_context_active_get(),
          data.manager,
          data.workbench.instance,
          data.overlay.instance,
          data.dtxl.color,
          data.dtxl.depth,
          data.dtxl.color_overlay,
          ctx.size,
          ctx.region->winx,
          ctx.region->winy,
          ctx.options.draw_background,
          rv.persp,
          rv.rflag & ~RV3D_NAVIGATING,
          rv.viewlock,
          rv.runtime_viewlock,
          ctx.active_tool);
  key.add(G_MAIN,
          &input,
          input.id.session_uid,
          DEG_get_input_view_layer(graph),
          ctx.scene,
          ctx.view_layer,
          ctx.obact,
          ctx.view_layer->basact,
          DEG_get_ctime(graph),
          input.r.cfra,
          input.r.subframe,
          scene.r.cfra,
          scene.r.subframe,
          scene.r.engine,
          scene.r.mode,
          scene.r.scemode,
          scene.r.border,
          scene.r.xsch,
          scene.r.ysch,
          scene.r.xasp,
          scene.r.yasp,
          scene.r.size,
          scene.display,
          scene.unit,
          scene.camera,
          scene.world);
  if (scene.world) {
    key.add(scene.world->miststa, scene.world->mistdist);
  }
  key.add(*theme,
          U.flag,
          U.gpu_flag,
          U.dpi,
          U.pixelsize,
          U.ui_scale,
          U.widget_unit,
          U.viewport_aa,
          U.coba_weight,
          U.edit_studio_light,
          U.light_param,
          U.light_ambient,
          G.debug,
          G.debug_value);
  return Reason::Hit;
}

static bool supported(const Object &ob)
{
  if (!DEG_is_evaluated(&ob) || !ob.runtime || ob.mode != OB_MODE_OBJECT ||
      (ob.base_flag & (BASE_FROM_DUPLI | BASE_FROM_SET)) || (ob.transflag & OB_DUPLI) ||
      (ob.dtx & OB_DRAWNAME) || ob.pd || ob.mpath || ob.rigidbody_constraint ||
      !ob.greasepencil_modifiers.is_empty() || !ob.particlesystem.is_empty() ||
      ob.runtime->sculpt_session)
  {
    return false;
  }
  /* Workbench and Overlay consume domain and particle caches directly. Hook
   * draws a separate center and target even for a disabled modifier. */
  for (const ModifierData &md : ob.modifiers) {
    if (ELEM(md.type, eModifierType_Fluid, eModifierType_ParticleSystem, eModifierType_Hook)) {
      return false;
    }
  }
  switch (ob.type) {
    case OB_EMPTY:
      return ob.empty_drawtype != OB_EMPTY_IMAGE && !ob.instance_collection;
    case OB_CAMERA:
    case OB_LAMP:
      return ob.data != nullptr;
    case OB_MESH: {
      const Mesh *mesh = id_cast<const Mesh *>(ob.data);
      /* A modifier can return a new no-Main mesh without a copy-on-eval tag.
       * Require the evaluated object's own assigned result in that case. */
      return mesh && mesh->runtime &&
             (DEG_is_evaluated(mesh) ||
              (ob.runtime->data_eval == &mesh->id && (mesh->id.tag & ID_TAG_NO_MAIN))) &&
             ELEM(mesh->runtime->wrapper_type, ME_WRAPPER_TYPE_MDATA, ME_WRAPPER_TYPE_SUBD) &&
             !mesh->runtime->edit_mesh && !mesh->runtime->subdiv_ccg;
    }
    default:
      return false;
  }
}

static void capture_geometry(Signature &out, const Object &ob)
{
  for (const bConstraint &con : ob.constraints) {
    out.relations.add(con.type);
    out.relations.add(con.flag);
    out.relations.add(con.ui_expand_flag);
    out.relations.add(con.enforce);
  }
  for (const ModifierData &md : ob.modifiers) {
    out.geometry.add(md.type);
    out.geometry.add(md.mode);
    out.geometry.add(md.persistent_uid);
    if (md.type == eModifierType_Subsurf) {
      const auto &sub = reinterpret_cast<const SubsurfModifierData &>(md);
      out.geometry.add(sub.levels);
      out.geometry.add(sub.flags);
      out.geometry.add(sub.quality);
    }
  }
  if (ob.type != OB_MESH) {
    return;
  }
  const Mesh *mesh = id_cast<const Mesh *>(ob.data);
  const auto &runtime = *mesh->runtime;
  auto &geometry = out.geometry;
  geometry.add(runtime.wrapper_type);
  geometry.add(runtime.subsurf_runtime_data);
  if (const SubsurfRuntimeData *sub = runtime.subsurf_runtime_data) {
    geometry.add(sub->settings.is_simple);
    geometry.add(sub->settings.is_adaptive);
    geometry.add(sub->settings.level);
    geometry.add(sub->settings.use_creases);
    geometry.add(sub->settings.vtx_boundary_interpolation);
    geometry.add(sub->settings.fvar_linear_interpolation);
    geometry.add(sub->resolution);
    geometry.add(sub->has_gpu_subdiv);
    geometry.add(sub->use_optimal_display);
    geometry.add(sub->use_loop_normals);
    geometry.add(sub->subdiv_gpu);
    if (sub->has_gpu_subdiv && runtime.batch_cache) {
      const auto *cache = runtime.batch_cache->subdiv_cache;
      geometry.add(cache);
      if (cache) {
        geometry.add(cache->resolution);
        geometry.add(cache->num_subdiv_verts);
        geometry.add(cache->num_subdiv_loops);
        geometry.add(cache->patch_coords);
        geometry.add(cache->corner_patch_coords);
      }
    }
    /* Observe the published wrapper without forcing lazy CPU evaluation. */
    if (runtime.wrapper_type == ME_WRAPPER_TYPE_SUBD) {
      geometry.add(runtime.mesh_eval);
      if (!sub->has_gpu_subdiv && runtime.mesh_eval) {
        mesh = runtime.mesh_eval;
      }
    }
  }
  geometry.add(mesh->runtime->batch_cache);
  geometry.add(mesh->verts_num);
  geometry.add(mesh->edges_num);
  geometry.add(mesh->faces_num);
  geometry.add(mesh->corners_num);
  for (const char *name : {mesh->active_color_attribute, mesh->default_color_attribute}) {
    out.shading.bytes(name ? name : "", name ? std::strlen(name) + 1 : 1);
  }
}

/* Hash CPU-written fields only. The GPU finalizer fills the fourth corner
 * components and the sphere. Disabled bounds and padding are unspecified. */
static void capture_resources(Signature &out, draw::Manager &manager)
{
  const uint count = manager.resource_handle_count();
  out.matrices.add(count);
  for (uint i = 0; i < count; ++i) {
    out.matrices.add(manager.matrix_buf.current()[i]);
    const ObjectBounds &bounds = manager.bounds_buf.current()[i];
    out.bounds.add(bounds.bounding_sphere.w);
    if (bounds.bounding_sphere.w != -1.0f) {
      for (const auto &corner : bounds.bounding_corners) {
        out.bounds.add(corner.xyz());
      }
    }
    const ObjectInfos &info = manager.infos_buf.current()[i];
    out.infos.add(info.orco_add);
    out.infos.add(info.orco_mul);
    out.infos.add(info.object_attrs_offset);
    out.infos.add(info.object_attrs_len);
    out.infos.add(info.ob_color);
    out.infos.add(info.index);
    out.infos.add(info.light_and_shadow_set_membership);
    out.infos.add(info.random);
    /* SET_FLAG_FROM_TEST leaves unused bits untouched. */
    out.infos.add(uint(info.flag) & 0x7fu);
    out.infos.add(info.shadow_terminator_normal_offset);
    out.infos.add(info.shadow_terminator_geometry_offset);
  }
}

struct Frame;
static thread_local Frame *active = nullptr;

struct Frame {
  Slot &slot;
  Key key;
  Signature signature;
  Reason gate;
  Reason decision;
  bool verify;
  bool gpu_subdiv = false;

  explicit Frame(DRWContext &ctx)
      : slot(ctx.view_data_active->retained),
        gate(prepare(ctx, key)),
        decision(slot.decide(gate, key)),
        verify(mode() == Mode::Verify)
  {
    /* Withdraw before touching any old pass, including on failure paths. */
    slot.replaying = false;
    slot.valid = false;
    active = gate == Reason::Hit ? this : nullptr;
    if (active && verify) {
      recording = &signature;
    }
  }

  ~Frame()
  {
    active = nullptr;
    recording = nullptr;
  }

  bool reuse(DRWContext &ctx)
  {
    if (decision != Reason::Hit || verify) {
      return false;
    }
    /* Keep the current side of every manager swap chain. Never start a
     * partial sync that could renumber handles in the other engine. */
    ctx.data->modules_begin_sync();
    workbench::retain_refresh(*ctx.view_data_active->workbench.instance);
    draw::overlay::retain_refresh(*ctx.view_data_active->overlay.instance);
    decision = key.epochs.changed(Epochs{});
    if (decision != Reason::Hit) {
      return false;
    }
    slot.replaying = true;
    slot.valid = true;
    counters.count(decision, false, false, slot.gpu_subdiv);
    return true;
  }

  void observe(const draw::ObjectRef &ref, uint first, uint end)
  {
    if (gate != Reason::Hit) {
      return;
    }
    if (ref.is_dupli()) {
      gate = Reason::Instance;
      return;
    }
    const Object &ob = *ref.object;
    if (!supported(ob)) {
      gate = Reason::Object;
      return;
    }
    if (ob.type == OB_MESH && !gpu_subdiv) {
      const auto &runtime = *id_cast<const Mesh *>(ob.data)->runtime;
      const auto *sub = runtime.subsurf_runtime_data;
      if (sub && sub->has_gpu_subdiv && runtime.batch_cache) {
        const auto *cache = runtime.batch_cache->subdiv_cache;
        gpu_subdiv = cache && cache->num_subdiv_verts && cache->resolution == sub->resolution;
      }
    }
    if (verify) {
      capture_geometry(signature, ob);
      auto &objects = signature.objects;
      objects.bytes(ob.id.name, std::strlen(ob.id.name) + 1);
      if (ob.id.lib) {
        objects.bytes(ob.id.lib->filepath, std::strlen(ob.id.lib->filepath) + 1);
      }
      objects.add(ref.object);
      objects.add(ob.id.session_uid);
      objects.add(ob.data);
      objects.add(ob.type);
      objects.add(ob.base_flag);
      objects.add(ob.visibility_flag);
      objects.add(ob.dt);
      objects.add(ob.dtx);
      objects.add(ob.transflag);
      objects.add(ob.object_to_world());
      objects.add(ob.world_to_object());
      objects.add(ob.color);
      objects.add(ob.id.us);
      objects.add(ob.id.flag);
      objects.add(ob.id.lib);
      objects.add(ob.parent);
      if (ob.parent) {
        objects.add(ob.runtime->parent_display_origin);
      }
      if (ob.type == OB_EMPTY) {
        objects.add(ob.empty_drawtype);
        objects.add(ob.empty_drawsize);
      }
      if (ob.type == OB_LAMP) {
        const Light &light = *id_cast<const Light *>(ob.data);
        objects.bytes(&light.type, sizeof(Light) - offsetof(Light, type));
      }
      if (ob.type == OB_CAMERA) {
        const Camera &camera = *id_cast<const Camera *>(ob.data);
        objects.bytes(&camera.type, offsetof(Camera, runtime) - offsetof(Camera, type));
      }
      objects.add(first);
      objects.add(end);
    }
  }

  void finish(DRWContext &ctx)
  {
    recording = nullptr;
    if (gate == Reason::Hit) {
      gate = key.epochs.changed(Epochs{});
    }
    if (gate == Reason::Hit && verify) {
      capture_resources(signature, *ctx.view_data_active->manager);
    }
    const bool mismatch = verify && !slot.matches(decision, gate, signature);
    if (mismatch) {
      fprintf(stderr,
              "MIXAR_DRAW_RETAIN ERROR sync mismatch region=%p gate=%s objects=%d matrices=%d "
              "bounds=%d infos=%d materials=%d groups=%d prototypes=%d geometry=%d "
              "relations=%d shading=%d\n",
              static_cast<void *>(ctx.region),
              names[size_t(gate)],
              slot.signature.objects != signature.objects,
              slot.signature.matrices != signature.matrices,
              slot.signature.bounds != signature.bounds,
              slot.signature.infos != signature.infos,
              slot.signature.materials != signature.materials,
              slot.signature.groups != signature.groups,
              slot.signature.prototypes != signature.prototypes,
              slot.signature.geometry != signature.geometry,
              slot.signature.relations != signature.relations,
              slot.signature.shading != signature.shading);
    }
    if (ctx.mode == DRWContext::VIEWPORT && ctx.v3d) {
      counters.count(decision == Reason::Hit || gate == Reason::Hit ? decision : gate,
                     verify,
                     mismatch,
                     gpu_subdiv);
    }
    if (gate == Reason::Hit && !mismatch) {
      slot.saved = std::move(key);
      slot.signature = signature;
      slot.gpu_subdiv = gpu_subdiv;
      slot.valid = true;
    }
  }
};

}  // namespace draw_retain
