# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Export Texture Set for Unreal: the conversion to Unreal's conventions (no Blender)."""

import io
import math
from pathlib import Path

import numpy as np

from mixar.modules.axf.core import unreal_maps as um
from mixar.modules.axf.core import unreal_textures as ut
from mixar.modules.axf.core.svbrdf_standard import spec_energy
from mixar.modules.axf.core.unreal_guide import guide_text

ROOT = Path(__file__).resolve().parents[2]


def _leather(h=8, w=8, tint=0.5, ior=1.99):
    return {"base": np.full((h, w, 3), 0.2), "metallic": 0.0, "roughness": np.full((h, w), 0.6),
            "specular_tint": np.full((h, w, 3), tint), "normal": np.full((h, w, 3), (0.6, 0.7, 0.9)),
            "ior": ior, "specular_level": 0.5, "coat_weight": 0.0, "coat_roughness": 0.03, "coat_ior": 1.5}


def test_specular_is_principled_f0_over_unreal_scale():
    r = um.unreal_maps(_leather(), "svbrdf")
    f0 = 0.5 * um.f0_from_ior(1.99)                      # tint x F0(IOR) x 2 x level 0.5
    assert np.allclose(r["maps"]["Specular"][..., 0], f0 / 0.08)
    assert r["stats"]["specular_clipped"] == 0.0
    r2 = um.unreal_maps(_leather(tint=1.0), "svbrdf")     # F0(1.99) = 0.109 > Unreal's 0.08
    assert r2["stats"]["specular_clipped"] == 1.0 and r2["maps"]["Specular"].max() == 1.0


def test_base_colour_undoes_principled_diffuse_dimming_for_dielectrics_only():
    src = _leather()
    r = um.unreal_maps(src, "svbrdf")
    e = spec_energy(np.full((8, 8), 0.6), np.full((8, 8, 3), 0.5 * um.f0_from_ior(1.99)))
    assert np.allclose(r["maps"]["BaseColor"], 0.2 * (1 - e))
    src["metallic"] = 1.0
    assert np.allclose(um.unreal_maps(src, "svbrdf")["maps"]["BaseColor"], 0.2)


def test_orm_packs_roughness_and_metallic_and_normals_are_directx():
    r = um.unreal_maps(_leather(), "svbrdf")
    orm = r["maps"]["ORM"]
    assert np.allclose(orm[..., 0], 1) and np.allclose(orm[..., 1], 0.6) and np.allclose(orm[..., 2], 0)
    assert np.allclose(r["maps"]["Normal"][0, 0], (0.6, 0.3, 0.9))          # green flipped


def test_car_paint_coat_and_two_normals():
    src = {"base": (0.3, 0.3, 0.32), "metallic": 0.7, "roughness": 0.4, "specular_tint": (1, 1, 1),
           "normal": np.full((4, 4, 3), (0.55, 0.45, 0.95)), "ior": 1.5, "specular_level": 0.5,
           "coat_weight": 1.0, "coat_roughness": 0.0, "coat_ior": 1.5}
    r = um.unreal_maps(src, "car_paint")
    m = r["maps"]
    assert np.allclose(m["ClearCoat"][..., 0], 1.0) and np.allclose(m["ClearCoat"][..., 1], 0.0)
    assert np.allclose(m["Normal"], (0.5, 0.5, 1.0))                        # flat coat: no orange peel
    assert np.allclose(m["BottomNormal"][0, 0], (0.55, 0.55, 0.95))         # the flakes, DirectX
    assert np.allclose(m["Specular"], 0.5)                                  # F0 0.04
    src.update(coat_ior=1.6, coat_weight=0.8)
    r = um.unreal_maps(src, "car_paint")
    fold = um.f0_from_ior(1.6) / 0.04
    assert math.isclose(r["stats"]["coat_fold"], fold) and np.allclose(r["maps"]["ClearCoat"][..., 0], min(0.8 * fold, 1))


def test_constant_maps_compact_to_4x4():
    assert ut.compact(np.full((64, 64, 3), 0.25)).shape == (4, 4, 3)
    v = np.full((64, 64, 3), 0.25); v[3, 3] = 0.3
    assert ut.compact(v).shape == (64, 64, 3)


def test_decode_linearises_srgb_and_flips_to_v_up():
    from PIL import Image

    a = np.zeros((2, 1, 3), np.uint8); a[0] = 188; a[1] = 0        # top row bright
    buf = io.BytesIO(); Image.fromarray(a).save(buf, "PNG")
    d = ut.decode({"bytes": buf.getvalue(), "srgb": True})
    assert d.shape == (2, 1, 3) and np.allclose(d[0], 0) and abs(d[1, 0, 0] - 0.5) < 0.01


def test_guide_names_pins_channels_and_losses():
    manifest = {"material": "Paint (Standard)", "kind": "car_paint", "shading_model": "Clear Coat",
                "stats": {"base_scale": 0.97, "specular_colour": 0.0, "specular_clipped": 0.0,
                          "coat_ior": 1.6, "coat_fold": 1.33, "coat_clipped": True},
                "maps": [{"file": "T_Paint_BottomNormal.png", "map": "BottomNormal", "pin": "Clear Coat Bottom Normal",
                          "srgb": False, "compression": "Normalmap", "uv_map": "AxF_Flakes", "constant": False,
                          "uv_channel": {"Body": 1}}]}
    text = guide_text(manifest)
    assert "Clear Coat Enable Second Normal" in text and 'UV map "AxF_Flakes" -> UV channel Body: 1' in text
    assert "IOR 1.600" in text and "clipped at 1" in text


def test_operator_contract():
    ops = (ROOT / "src/scripts/mixar/modules/axf/ui/operators/axf_unreal_ops.py").read_text(encoding="utf-8")
    assert 'bl_idname = "mixie.axf_export_unreal_textures"' in ops and "threading.Thread" in ops
    panel = (ROOT / "src/scripts/mixar/modules/axf/ui/panels/axf_material_panel.py").read_text(encoding="utf-8")
    assert '"mixie.axf_export_unreal_textures"' in panel
    core = (ROOT / "src/scripts/mixar/modules/axf/core/unreal_textures.py").read_text(encoding="utf-8")
    assert "packed_file.data" in core          # main thread copies bytes; decoding is on the worker
