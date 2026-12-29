# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Bake to Standard Material for SVBRDF scans, orange peel and what a bake cannot carry:
the numpy maths (no Blender) and the operator's contract (source level)."""

import math
from pathlib import Path

import numpy as np

from mixar.modules.axf.core import svbrdf_standard as ss
from mixar.modules.axf.core.standard_coat import coat_normal_map

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "src/scripts/mixar/modules/axf/core"
OPS = ROOT / "src/scripts/mixar/modules/axf/ui/operators/axf_standard_ops.py"


def _atlas(h=6, w=8, model=ss.MODEL_GGX, f0=0.04, ks=1.0, kd=(0.1, 0.05, 0.02),
           lobes=(0.09, 0.0, 0.0), normal=(0.3, -0.2, 0.93)):
    """An atlas as the importer writes it: four W x H tiles plus the parameter row."""
    a = np.zeros((h + 1, 4 * w, 4), np.float32)
    a[:h, :w, :3] = kd
    a[:h, w:2 * w, :3] = ks
    a[:h, 2 * w:3 * w, :3] = lobes
    n = np.asarray(normal, np.float64)
    a[:h, 3 * w:, :3] = n / np.linalg.norm(n)
    a[h, 0] = (1.0, model, f0, 0.0)
    return a


def test_ggx_texel_maps_to_principled_in_closed_form():
    a = _atlas(ks=np.array([0.5, 1.0, 2.0]))
    m = ss.standard_maps(a)
    f0_axf = np.array([0.5, 1.0, 2.0]) * 0.04                  # ks x F0 at normal incidence
    f0_principled = m["specular_tint"][0, 0] * ss.f0_from_ior(m["ior"])
    assert np.allclose(f0_principled, f0_axf, rtol=1e-5)
    assert m["specular_tint"].max() <= 1.0 and m["spec_clipped"] == 0.0
    assert np.allclose(m["roughness"], math.sqrt(0.09))         # Principled alpha = roughness^2
    # The diffuse is lifted by the specular layer's reflectance Principled takes off it.
    e = ss.spec_energy(np.array(math.sqrt(0.09)), f0_axf)
    assert np.allclose(m["base"][0, 0], np.array([0.1, 0.05, 0.02]) / (1 - e), rtol=1e-5)
    assert 0.03 < float(e[1]) < f0_axf[1] + (1 - f0_axf[1]) / 21    # below the roughness-blind form
    assert m["fresnel"] and m["anisotropic_share"] == 0.0


def test_scan_maps_never_share_a_usd_basename(monkeypatch, tmp_path):
    import sys
    import tempfile
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from mixar.modules.axf.core import standard_flakes, svbrdf_bake

    monkeypatch.setitem(sys.modules, "OpenImageIO", MagicMock())
    monkeypatch.setattr(tempfile, "mkdtemp", lambda prefix: str(tmp_path))

    def names(name):
        mat = SimpleNamespace(name=name, get=lambda key, default: default)
        job = dict(stem=standard_flakes.bake_stem(mat), atlas=_atlas(), controls={},
                   tile_m=(0.012, 0.009), not_carried={})
        results = []
        svbrdf_bake.start(job, results.append).join()
        return {Path(p).name for p in results[0]["maps"].values()}

    leather = names("AxF Leather")
    assert len(leather) == 4 and all("Leather" in name for name in leather)
    assert leather == names("AxF Leather")
    assert leather.isdisjoint(names("AxF Leather.001"))


def test_spec_energy_falls_with_roughness_and_rises_with_f0():
    r = np.array([0.0, 0.3, 0.6, 0.9])
    e = ss.spec_energy(r, np.full((4, 1), 0.04))[:, 0]
    assert (np.diff(e[1:]) < 0).all() and 0.04 < e[0] < 0.12 and e[-1] > 0.0
    assert (ss.spec_energy(r, np.full((4, 1), 0.5))[:, 0] > e).all()


def test_one_ior_covers_the_texels_and_outliers_are_clipped_and_counted():
    a = _atlas(h=50, w=50, ks=1.0)
    a[0, 50 + 0, :3] = 80.0                                       # one mirror-bright texel
    m = ss.standard_maps(a)
    # 99.9th percentile: one texel in 2500 sits above it and is clipped, the rest fit.
    assert 0 < m["spec_clipped"] <= 1 / 2500 + 1e-9
    assert m["f0_ref"] <= ss.F0_MAX


def test_node_controls_enter_as_the_kernel_applies_them():
    a = _atlas()
    m0 = ss.standard_maps(a)
    m = ss.standard_maps(a, diffuse_tint=(2, 1, 1), specular_tint=(0.5, 0.5, 0.5), roughness=4.0,
                         normal_strength=0.0)
    assert m["base"][0, 0, 0] > 1.9 * m0["base"][0, 0, 0] * 0.99
    assert np.allclose(m["specular_tint"] * ss.f0_from_ior(m["ior"]), 0.5 * 0.04, rtol=1e-5)
    assert np.allclose(m["roughness"], math.sqrt(0.36))
    assert np.allclose(m["normal"], (0.5, 0.5, 1.0))               # strength 0: flat


def test_normal_map_keeps_its_frame_and_strength_scales_the_tilt():
    n = np.array([0.3, -0.2, 0.93]); n /= np.linalg.norm(n)
    m = ss.standard_maps(_atlas())
    assert np.allclose(m["normal"][0, 0] * 2 - 1, n, atol=1e-6)
    m2 = ss.standard_maps(_atlas(), normal_strength=2.0)
    t = np.array([2 * n[0], 2 * n[1], n[2]]); t /= np.linalg.norm(t)
    assert np.allclose(m2["normal"][0, 0] * 2 - 1, t, atol=1e-6)


def test_ward_without_fresnel_and_anisotropy_is_reported():
    a = _atlas(model=ss.MODEL_WARD, ks=0.05, lobes=(0.1, 0.4, 0.0))
    m = ss.standard_maps(a)
    assert not m["fresnel"]
    assert np.allclose(m["specular_tint"] * ss.f0_from_ior(m["ior"]), 0.05, rtol=1e-5)
    assert np.allclose(m["roughness"], math.sqrt(math.sqrt(0.1 * 0.4)))
    assert m["anisotropic_share"] == 1.0


def test_coat_normal_map_scales_the_orange_peel_tilt():
    rows = np.zeros((4, 4, 4), np.float32)
    rows[..., :3] = (0.1, 0.0, math.sqrt(1 - 0.01))
    assert coat_normal_map(rows, 0.0) is None and coat_normal_map(None, 1.0) is None
    one = coat_normal_map(rows, 1.0) * 2 - 1
    two = coat_normal_map(rows, 2.0) * 2 - 1
    assert np.allclose(np.linalg.norm(two, axis=-1), 1.0, atol=1e-6)
    assert np.allclose(one[..., 0], 0.1, atol=1e-6)
    assert two[0, 0, 0] / two[0, 0, 2] == np.float32(two[0, 0, 0] / two[0, 0, 2])
    assert math.isclose(two[0, 0, 0] / two[0, 0, 2], 2 * one[0, 0, 0] / one[0, 0, 2], rel_tol=1e-5)


class _Sock:
    def __init__(self, linked=False, src=None):
        self.is_linked = linked
        self.links = [type("L", (), {"from_node": src})()] if linked else []


class _Inputs(dict):
    def get(self, k, d=None):
        return dict.get(self, k, d)


class _Node:
    def __init__(self, idname, inputs=None, active=True):
        self.bl_idname = idname
        self.inputs = _Inputs(inputs or {})
        self.is_active_output = active


def test_not_carried_lists_linked_controls_and_other_shading():
    from mixar.modules.axf.core import bake_checks as bc

    axf = _Node("ShaderNodeBsdfAxFSvbrdf", {"Diffuse Tint": _Sock(True), "Roughness": _Sock()})
    mix = _Node("ShaderNodeMixShader")
    out = _Node("ShaderNodeOutputMaterial", {"Surface": _Sock(True, mix), "Displacement": _Sock(True)})
    mat = type("M", (), {"node_tree": type("T", (), {"nodes": [axf, mix, out]})()})()
    nc = bc.not_carried(mat, axf, bc.SVBRDF_CONTROLS, ("ShaderNodeBsdfAxFSvbrdf",))
    assert nc["linked"] == ["Diffuse Tint"]
    assert nc["other"] == [bc.SURFACE_NOT_DIRECT, bc.DISPLACEMENT]
    clean_out = _Node("ShaderNodeOutputMaterial", {"Surface": _Sock(True, axf)})
    axf2 = _Node("ShaderNodeBsdfAxFSvbrdf", {})
    mat2 = type("M", (), {"node_tree": type("T", (), {"nodes": [axf2, clean_out]})()})()
    clean_out.inputs["Surface"] = _Sock(True, axf2)
    assert bc.not_carried(mat2, axf2, bc.SVBRDF_CONTROLS, ("ShaderNodeBsdfAxFSvbrdf",)) == {"linked": [], "other": []}


def test_tile_uvs_are_metres_over_the_tile():
    from mixar.modules.axf.core.bake_uv import tile_uvs

    m = np.array([[0.012, 0.009], [0.024, -0.0045]])
    assert np.allclose(tile_uvs(m, (0.012, 0.009)), [[1, 1], [2, -0.5]])
    assert np.allclose(tile_uvs(m, 0.006), [[2, 1.5], [4, -0.75]])


def test_bake_contract():
    ops = OPS.read_text(encoding="utf-8")
    assert "svbrdf_bake.start(svbrdf_bake.gather(mat), done)" in ops
    assert "bake_checks.summary(result.get(\"not_carried\"))" in ops
    svb = (CORE / "svbrdf_bake.py").read_text(encoding="utf-8")
    assert "threading.Thread" in svb and 'UV_NAME = "AxF_Maps"' in svb
    assert '"Specular IOR Level"].default_value = 0.5' in svb
    std = (CORE / "standard_bake.py").read_text(encoding="utf-8")
    assert "standard_coat.wire(nt, p, image)" in std and "bake_checks.not_carried(" in std
    coat = (CORE / "standard_coat.py").read_text(encoding="utf-8")
    assert 'principled.inputs["Coat Normal"]' in coat and 'UV_NAME = "AxF_Coat"' in coat
    uv = (CORE / "bake_uv.py").read_text(encoding="utf-8")
    assert "fm.MAPPING_UV" in uv and "box_uvs_metres" in uv

