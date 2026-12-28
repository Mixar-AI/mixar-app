/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Included inside undo_tabs. These are comparison ranges, never restore
 * instructions. Use exact SDNA owner and declarator, including nested structs.
 * In particular a new pointer called "runtime" does not qualify by name. */
struct DerivedField {
  int offset, size;
  uint8_t bits = 0xff;
};

static bool reader_cache(const std::string &type, const std::string &member)
{
  /* Unconditional assignments in the pinned blend_read callbacks. Omit
   * optional links and any field whose saved value decides what to load. */
  static const std::unordered_map<std::string, std::vector<std::string>> reset = {
      /* curveprofile.cc resets the two samples and rewrites back-pointers.
       * BKE_curveprofile_init -> update increments the UI generation. */
      {"CurveProfile", {"*table", "*segments", "changed_timestamp"}},
      {"CurveProfilePoint", {"*profile"}},
      {"CurveMap", {"*table", "*premultable"}},
      /* modifier.cc and the corresponding MOD_* blend_read functions. */
      {"ModifierData", {"*runtime", "*error"}},
      {"NodesModifierData", {"*runtime"}},
      {"GreasePencilLineartModifierData", {"*runtime"}},
      {"ArmatureModifierData", {"(*vert_coords_prev)[3]"}},
      {"ClothModifierData", {"*clothObject", "*hairdata", "*solver_result"}},
      {"CorrectiveSmoothDeltaCache", {"(*deltas)[3]", "deltas_num"}},
      {"SurfaceModifierData_Runtime",
       {"(*vert_positions_prev)[3]",
        "(*vert_velocities)[3]",
        "*mesh",
        "*bvhtree",
        "cfra_prev",
        "verts_num"}},
      {"ExplodeModifierData", {"*facepa"}},
      {"LaplacianDeformModifierData", {"*cache_system"}},
      {"MeshSeqCacheModifierData", {"*reader"}},
      {"OceanModifierData", {"*ocean", "*oceancache"}},
      {"ParticleSystemModifierData", {"*mesh_final", "*mesh_original"}},
      {"CollisionModifierData",
       {"(*x)[3]",
        "(*xnew)[3]",
        "(*current_x)[3]",
        "(*current_xnew)[3]",
        "(*current_v)[3]",
        "(*vert_tris)[3]",
        "*bvhtree",
        "time_x",
        "time_xnew",
        "mvert_num",
        "tri_num",
        "is_static"}},
      {"FluidDomainSettings",
       {"*fluid",
        "*tex_density",
        "*tex_color",
        "*tex_shadow",
        "*tex_flame",
        "*tex_flame_coba",
        "*tex_coba",
        "*tex_field",
        "*tex_velocity_x",
        "*tex_velocity_y",
        "*tex_velocity_z",
        "*tex_wt"}},
      {"FluidFlowSettings", {"*mesh", "*verts_old"}},
      {"FluidEffectorSettings", {"*mesh", "*verts_old"}},
      /* direct_link_pointcache, particle, object and rigid-body readers. */
      {"PointCache",
       {"*edit", "(*free_edit)()", "*cached_frames", "cached_frames_len", "simframe"}},
      {"SoftBody", {"*bpoint", "*bspring", "*scratch"}},
      {"RigidBodyWorld", {"**objects"}},
      {"RigidBodyOb", {"*shared"}},
      {"RigidBodyCon", {"*physics_constraint"}},
      {"ParticleSystem",
       {"*effectors",
        "*edit",
        "**pathcache",
        "**childcache",
        "*pdd",
        "*tree",
        "*bvhtree",
        "*orig_psys",
        "*batch_cache"}},
      /* ID and animation readers rebuild lookup tables, draw and solver
       * caches, driver expressions and external handles from serialized input. */
      {"GreasePencilModifierData", {"*error"}},
      {"Material", {"*texpaintslot"}},
      {"bNode", {"*typeinfo", "*runtime"}},
      {"bNodeTreeInterface", {"*runtime"}},
      {"IDPropertyData", {"*children_map"}},
      {"AssetMetaData", {"*local_type_info"}},
      {"bNodeSocketValueMenu", {"*enum_items", "runtime_flag"}},
      {"bNodeTree", {"*typeinfo", "*runtime"}},
      {"bNodeSocket", {"*typeinfo", "*runtime"}},
      {"PreviewImage", {"*runtime"}},
      {"bSound", {"*runtime"}},
      {"bPose", {"*runtime"}},
      {"MaskSpline", {"*runtime"}},
      {"MovieTracking", {"*stats"}},
      {"PointCloud", {"*runtime"}},
      {"AttributeStorage", {"*runtime"}},
      {"ShaderFxData", {"*error"}},
      {"AnimData", {"**driver_array"}},
      {"ChannelDriver", {"*expr_comp", "*expr_simple"}},
      {"FCurve", {"*runtime"}},
      {"bPoseChannel", {"*draw_data"}},
      {"bMotionPath", {"*points_vbo", "*batch_line", "*batch_points", "*runtime"}},
      {"bArmature", {"*bonehash", "*runtime"}},
      {"Curve", {"*batch_cache"}},
      {"Lattice", {"*batch_cache"}},
      {"VFont", {"*data", "*temp_pf"}},
      {"CacheFile", {"*handle", "*handle_readers"}},
      {"bTransformCacheConstraint", {"*reader"}},
      {"Text", {"*compiled"}},
      {"TextLine", {"*format"}},
      {"MovieClip", {"*anim", "*tracking_context"}},
      {"Volume", {"*runtime"}},
      {"GreasePencil", {"*runtime"}},
      {"CurvesGeometry", {"*runtime"}},
      {"Paint", {"*runtime"}},
  };
  const auto it = reset.find(type);
  return it != reset.end() &&
         std::find(it->second.begin(), it->second.end(), member) != it->second.end();
}

static std::vector<DerivedField> derived_layout(const SDNA &dna, int index)
{
  const auto *st = dna.structs[index];
  const std::string type(dna.types[st->type_index]);
  std::vector<DerivedField> result;
  int off = 0;
  for (int i = 0; i < st->members_num; ++i) {
    const auto &m = st->members[i];
    const std::string name(dna.members[m.member_index]);
    const bool pointer = name.starts_with("*") || name.starts_with("(*");
    const int stride = pointer ? dna.pointer_size : dna.types_size[m.type_index];
    const int count = dna.members_array_num[m.member_index];
    if (count == 1 && (pointer || stride == 4 || stride == 1) && reader_cache(type, name)) {
      result.push_back({off, stride});
    }
    else if (name == "flag" && count == 1 && !pointer &&
             ((type == "ParticleSystemModifierData" && stride == 2) ||
              (type == "PointCache" && stride == 4)))
    {
      /* MOD_particlesystem.cc clears psys_updated and sets file_loaded.
       * direct_link_pointcache clears SIMULATION_VALID. INFO_DIRTY
       * only invalidates the UI summary. Preserve the RNA-visible redo
       * flags, storage settings and all unknown bits. */
      const uint16_t one = 1;
      const bool little = *reinterpret_cast<const uint8_t *>(&one) != 0;
      const int low = little ? 0 : stride - 1;
      if (type == "PointCache") {
        result.push_back({off + low, 1, uint8_t(PTCACHE_SIMULATION_VALID)});
        result.push_back({off + (little ? 1 : stride - 2), 1, uint8_t(PTCACHE_FLAG_INFO_DIRTY >> 8)});
      }
      else {
        result.push_back({off + low, 1, 6});
      }
    }
    else if (!pointer && m.type_index >= SDNA_TYPE_RAW_DATA) {
      const int child = DNA_struct_find_index_without_alias(&dna, dna.types[m.type_index]);
      if (child >= 0) {
        for (const DerivedField field : derived_layout(dna, child)) {
          for (int j = 0; j < count; ++j) {
            result.push_back({off + j * stride + field.offset, field.size, field.bits});
          }
        }
      }
    }
    off += count * stride;
  }
  if (off != dna.types_size[st->type_index]) {
    result.clear();
  }
  return result;
}

static const std::vector<DerivedField> &derived_fields(const SDNA &dna, int index)
{
  /* Main-thread only. Keep offsets, no references into session DNA. */
  static std::unordered_map<int, std::vector<DerivedField>> cache;
  auto [it, added] = cache.try_emplace(index);
  if (added) {
    it->second = derived_layout(dna, index);
  }
  return it->second;
}
