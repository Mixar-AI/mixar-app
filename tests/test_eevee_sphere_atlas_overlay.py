# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pin the atlas allocation failure path and the render exits for mixar-backend#2134."""

from pathlib import Path
import re

EEVEE = Path(__file__).resolve().parents[1] / "src/source/blender/draw/engines/eevee"


def body(file, signature):
    text = (EEVEE / file).read_text(encoding="utf-8")
    start = text.index(signature)
    return text[start:text.index("\n}", start)]


def test_failed_creation_or_replacement_cannot_query_mips():
    atlas = body("eevee_lightprobe_sphere.cc", "bool SphereProbeModule::ensure_atlas()")
    create = atlas.index("if (probes_tx_.ensure_2d_array(")
    views = atlas.index("probes_tx_.ensure_mip_views()")
    guard = atlas[create:views]
    assert re.search(r"if \(!probes_tx_\.is_valid\(\)\) \{\s+return false;\s+\}", guard)
    assert views < atlas.index("GPU_texture_clear(") < atlas.index("GPU_texture_mipmap_mode(")
    assert atlas.index("GPU_texture_mipmap_mode(") < atlas.index("return true;")
    assert atlas.rstrip().endswith("return false;")  # no resize on valid reuse


def test_fault_is_one_shot_and_only_in_background_event_simulation():
    atlas = body("eevee_lightprobe_sphere.cc", "bool SphereProbeModule::ensure_atlas()")
    gate = atlas.index("if (G.background && (G.f & G_FLAG_EVENT_SIMULATE) && G.debug_value == 2134)")
    assert gate < atlas.index("G.debug_value = 0;") < atlas.index("probes_tx_.free();")
    assert atlas.index("probes_tx_.free();") < atlas.index("if (!probes_tx_.is_valid())")


def test_missing_atlas_stops_capture_and_reports_before_readback():
    file = "eevee_instance.cc"
    sync = body(file, "void Instance::end_sync()")
    guard = sync.index("if (!sphere_probes.octahedral_probes_texture().is_valid())")
    assert sync.index("sphere_probes.end_sync();") < guard < sync.index("skip_render_ = true;")
    for signature in ("void Instance::render_sample()", "void Instance::light_bake_irradiance("):
        render = body(file, signature)
        before_capture = render[render.index("render_sync();"):render.index("capture_view.render_world();")]
        assert "while (!skip_render_" in before_capture
        assert re.search(r"if \(skip_render_\) \{\s+return;", before_capture)
    frame = body(file, "void Instance::render_frame(")
    after_sample = frame[frame.index("this->render_sample();"):frame.index("this->film.cryptomatte_sort();")]
    assert re.search(r"if \(skip_render_\) \{\s+samples_in_flight->end_work\(\);\s+"
                     r"RE_engine_report\(engine, RPT_ERROR, info_\.c_str\(\)\);\s+return;", after_sample)
