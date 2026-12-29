/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Included in SceneSnapshot. Preserve mapped ID identities, normalize links into
 * owned lists and copy variable-length data while the allocation is still live. */
void text_field(StringRef type, StringRef name, const char *s)
{
  value(name, s != nullptr, type);
  if (s) {
    record(name, s, strlen(s) + 1, type);
  }
}

template<typename T> void optional_data(StringRef type, const T *data)
{
  value("present", data != nullptr, type);
  if (data) {
    capture(type, *data);
  }
}

template<typename T> void numeric_ui(StringRef type, const T &ui)
{
  capture(type, ui);
  if (ui.default_array && ui.default_array_len > 0) {
    record(
        "default_array", ui.default_array, sizeof(*ui.default_array) * ui.default_array_len, type);
  }
}

void property_ui(const IDProperty &p)
{
  const IDPropertyUIData *ui = p.ui_data;
  value("ui_data", ui != nullptr, "IDProperty");
  if (!ui) {
    return;
  }
  text_field("IDPropertyUIData", "description", ui->description);
  switch (p.type == IDP_ARRAY ? int(p.subtype) : int(p.type)) {
    case IDP_INT: {
      const auto &data = *reinterpret_cast<const IDPropertyUIDataInt *>(ui);
      numeric_ui("IDPropertyUIDataInt", data);
      for (int i = 0; i < data.enum_items_num; ++i) {
        const auto &item = data.enum_items[i];
        capture("IDPropertyUIDataEnumItem", item);
        text_field("IDPropertyUIDataEnumItem", "identifier", item.identifier);
        text_field("IDPropertyUIDataEnumItem", "name", item.name);
        text_field("IDPropertyUIDataEnumItem", "description", item.description);
      }
      break;
    }
    case IDP_FLOAT:
    case IDP_DOUBLE:
      numeric_ui("IDPropertyUIDataFloat", *reinterpret_cast<const IDPropertyUIDataFloat *>(ui));
      break;
    case IDP_BOOLEAN:
      numeric_ui("IDPropertyUIDataBool", *reinterpret_cast<const IDPropertyUIDataBool *>(ui));
      break;
    case IDP_ID:
      capture("IDPropertyUIDataID", *reinterpret_cast<const IDPropertyUIDataID *>(ui));
      break;
    case IDP_STRING: {
      const auto &data = *reinterpret_cast<const IDPropertyUIDataString *>(ui);
      capture("IDPropertyUIDataString", data);
      text_field("IDPropertyUIDataString", "default_value", data.default_value);
      break;
    }
    default:
      invalid("IDProperty", "ui_data", "unsupported_type", int(p.type), 0);
  }
}

void properties(StringRef name, const IDProperty *p)
{
  value(name, p != nullptr, "IDProperty");
  if (!p) {
    return;
  }
  capture("IDProperty", *p);
  const void *ptr = p->data.pointer;
  if (p->type == IDP_GROUP) {
    for (const IDProperty &child : p->data.group) {
      properties("child", &child);
    }
    value("end_group", true, "IDProperty");
  }
  else if (p->type == IDP_ID) {
    value("id", ptr, "IDProperty");
  }
  else if (p->type == IDP_STRING || p->type == IDP_ARRAY || p->type == IDP_IDPARRAY) {
    if (p->len < 0 || (!ptr && p->len)) {
      invalid("IDProperty", "data", "payload", p->len, 0);
      return;
    }
    if (p->type == IDP_IDPARRAY) {
      for (int i = 0; i < p->len; ++i) {
        properties("item", &static_cast<const IDProperty *>(ptr)[i]);
      }
    }
    else if (p->type == IDP_ARRAY && p->subtype == IDP_GROUP) {
      for (int i = 0; i < p->len; ++i) {
        properties("item", static_cast<const IDProperty *const *>(ptr)[i]);
      }
    }
    else if (p->len) {
      const size_t stride = p->type == IDP_STRING || p->subtype == IDP_BOOLEAN ? 1 :
                            p->subtype == IDP_DOUBLE                           ? sizeof(double) :
                                                                                 sizeof(int);
      record("data", ptr, stride * p->len, "IDProperty");
    }
  }
  property_ui(*p);
}

void control_points(const CurveMapping &mapping)
{
  for (const CurveMap &map : mapping.cm) {
    for (int i = 0; map.curve && i < map.totpoint; ++i) {
      capture("CurveMapPoint", map.curve[i]);
    }
  }
}

void modifier_data(const StripModifierData &mod)
{
  switch (mod.type) {
    case eSeqModifierType_Compositor: {
      const auto &effect = reinterpret_cast<const SequencerCompositorModifierData &>(mod);
      capture("SequencerCompositorModifierData", effect);
      value("node_group", effect.node_group, "SequencerCompositorModifierData");
      break;
    }
    case eSeqModifierType_Curves: {
      const auto &data = reinterpret_cast<const CurvesModifierData &>(mod);
      capture("CurvesModifierData", data);
      control_points(data.curve_mapping);
      break;
    }
    case eSeqModifierType_HueCorrect: {
      const auto &data = reinterpret_cast<const HueCorrectModifierData &>(mod);
      capture("HueCorrectModifierData", data);
      control_points(data.curve_mapping);
      break;
    }
    case eSeqModifierType_SoundEqualizer:
      for (const EQCurveMappingData &item :
           reinterpret_cast<const SoundEqualizerModifierData &>(mod).graphics)
      {
        capture("EQCurveMappingData", item);
        control_points(item.curve_mapping);
      }
      break;
    case eSeqModifierType_ColorBalance:
      capture("ColorBalanceModifierData", reinterpret_cast<const ColorBalanceModifierData &>(mod));
      break;
    case eSeqModifierType_BrightContrast:
      capture("BrightContrastModifierData",
              reinterpret_cast<const BrightContrastModifierData &>(mod));
      break;
    case eSeqModifierType_WhiteBalance:
      capture("WhiteBalanceModifierData", reinterpret_cast<const WhiteBalanceModifierData &>(mod));
      break;
    case eSeqModifierType_Tonemap:
      capture("SequencerTonemapModifierData",
              reinterpret_cast<const SequencerTonemapModifierData &>(mod));
      break;
    case eSeqModifierType_Pitch:
      capture("PitchModifierData", reinterpret_cast<const PitchModifierData &>(mod));
      break;
    case eSeqModifierType_Echo:
      capture("EchoModifierData", reinterpret_cast<const EchoModifierData &>(mod));
      break;
    default:
      break;
  }
}

void strip_effect(const Strip &strip)
{
  const void *data = strip.effectdata;
  value("effectdata", data != nullptr, "Strip");
  if (!data) {
    return;
  }
  switch (strip.type) {
    case STRIP_TYPE_COMPOSITOR: {
      const auto &effect = *static_cast<const CompositorEffectVars *>(data);
      value("node_group", effect.node_group, "CompositorEffectVars");
      properties("system_properties", effect.system_properties);
      break;
    }
    case STRIP_TYPE_TEXT: {
      const auto &text = *static_cast<const TextVars *>(data);
      capture("TextVars", text);
      text_field("TextVars", "text_ptr", text.text_ptr);
      value("text_font", text.text_font, "TextVars");
      break;
    }
#define CAPTURE_EFFECT(code, type) \
  case code: \
    capture(#type, *static_cast<const type *>(data)); \
    break
      CAPTURE_EFFECT(STRIP_TYPE_COLOR, SolidColorVars);
      CAPTURE_EFFECT(STRIP_TYPE_WIPE, WipeVars);
      CAPTURE_EFFECT(STRIP_TYPE_GLOW, GlowVars);
      CAPTURE_EFFECT(STRIP_TYPE_SPEED, SpeedControlVars);
      CAPTURE_EFFECT(STRIP_TYPE_GAUSSIAN_BLUR, GaussianBlurVars);
      CAPTURE_EFFECT(STRIP_TYPE_COLORMIX, ColorMixVars);
#undef CAPTURE_EFFECT
    default:
      break;
  }
}

using StripMap = std::unordered_map<const Strip *, size_t>;
void index_strips(const ListBaseT<Strip> &items, StripMap &indices)
{
  for (const Strip &strip : items) {
    indices.emplace(&strip, indices.size() + 1);
    index_strips(strip.seqbase, indices);
  }
}

void strip_link(StringRef name, const Strip *strip, const StripMap &indices)
{
  if (strip && !indices.contains(strip)) {
    invalid("Strip", name, "external_strip", 1, 0);
    return;
  }
  value(name, strip ? indices.at(strip) : size_t(0), "Strip");
}

void strips(const ListBaseT<Strip> &items, const StripMap &indices)
{
  for (const Strip &strip : items) {
    capture("Strip", strip);
    strip_link("input1", strip.input1, indices);
    strip_link("input2", strip.input2, indices);
    value("scene", strip.scene, "Strip");
    value("scene_camera", strip.scene_camera, "Strip");
    text_field("Strip", "scene_view_layer_name", strip.scene_view_layer_name);
    value("clip", strip.clip, "Strip");
    value("mask", strip.mask, "Strip");
    value("sound", strip.sound, "Strip");
    properties("prop", strip.prop);
    properties("system_properties", strip.system_properties);
    optional_data("Stereo3dFormat", strip.stereo3d_format);
    optional_data("StripData", strip.data);
    if (strip.data) {
      const StripData &data = *strip.data;
      optional_data("StripProxy", data.proxy);
      optional_data("StripCrop", data.crop);
      optional_data("StripTransform", data.transform);
      for (int i = 0; data.stripdata && i < data.stripdata_num; ++i) {
        capture("StripElem", data.stripdata[i]);
      }
    }
    for (int i = 0; strip.retiming_keys && i < strip.retiming_keys_num; ++i) {
      capture("SeqRetimingKey", strip.retiming_keys[i]);
    }
    strip_effect(strip);
    for (const StripModifierData &mod : strip.modifiers) {
      capture("StripModifierData", mod);
      value("mask_id", mod.mask_id, "StripModifierData");
      strip_link("mask_strip", mod.mask_strip, indices);
      properties("system_properties", mod.system_properties);
      modifier_data(mod);
    }
    for (const StripConnection &link : strip.connections) {
      strip_link("connection", link.strip_ref, indices);
    }
    for (const SeqTimelineChannel &channel : strip.channels) {
      capture("SeqTimelineChannel", channel);
    }
    strips(strip.seqbase, indices);
  }
  value("end_seqbase", true, "Strip");
}

void owned_data(const Scene &scene)
{
  properties("properties", scene.id.properties);
  properties("system_properties", scene.id.system_properties);
  properties("layer_properties", scene.layer_properties);
  properties("shading", scene.display.shading.prop);
  value("gpd", scene.gpd);
  optional_data("CurveMapping", scene.view_settings.curve_mapping);
  if (scene.view_settings.curve_mapping) {
    control_points(*scene.view_settings.curve_mapping);
  }
  for (const SceneCompositorEffect &effect : scene.compositor_effects) {
    capture("SceneCompositorEffect", effect);
    value("node_group", effect.node_group, "SceneCompositorEffect");
    properties("system_properties", effect.system_properties);
  }
  for (const TimeMarker &marker : scene.markers) {
    capture("TimeMarker", marker);
    value("camera", marker.camera, "TimeMarker");
    properties("prop", marker.prop);
  }
  for (const KeyingSet &set : scene.keyingsets) {
    capture("KeyingSet", set);
    for (const KS_Path &path : set.paths) {
      capture("KS_Path", path);
      value("id", path.id, "KS_Path");
      text_field("KS_Path", "rna_path", path.rna_path);
    }
  }
  for (const SceneRenderView &view : scene.r.views) {
    capture("SceneRenderView", view);
  }
  optional_data("Editing", scene.ed);
  if (const Editing *ed = scene.ed) {
    StripMap indices;
    index_strips(ed->seqbase, indices);
    strip_link("act_strip", ed->act_strip, indices);
    strip_link("current_meta_strip", ed->current_meta_strip, indices);
    for (const MetaStack &meta : ed->metastack) {
      capture("MetaStack", meta);
      strip_link("old_strip", meta.old_strip, indices);
      strip_link("parent_strip", meta.parent_strip, indices);
    }
    for (const SeqTimelineChannel &channel : ed->channels) {
      capture("SeqTimelineChannel", channel);
    }
    strips(ed->seqbase, indices);
  }
}
