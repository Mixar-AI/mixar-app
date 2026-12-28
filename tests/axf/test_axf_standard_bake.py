# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Bake to Standard Material: the numpy fit (no Blender) and the operator's contract
(source level, since bpy is a mock here)."""

import ast
import math
from pathlib import Path
import re
import sys
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import numpy as np

from mixar.modules.axf.core import standard_fit as sf

ROOT = Path(__file__).resolve().parents[2]
OPS = ROOT / "src/scripts/mixar/modules/axf/ui/operators/axf_standard_ops.py"
BAKE = ROOT / "src/scripts/mixar/modules/axf/core/standard_bake.py"


def _paint(colour=(0.6, 0.05, 0.05), kd=0.6, lobe=(0.3, 0.25, 0.04)):
    """A minimal RGB CarPaint2 model: a flat colour table, one Cook-Torrance lobe."""
    return {"kd": kd, "ior": 1.5, "refractive": True, "lobes": np.array([lobe], float),
            "table": np.tile(np.asarray(colour, float), (16, 16, 1)),
            "table_space": "srgb_e", "table_texel_offset": 0.5}


def test_principled_model_is_physical():
    L, V, _ = sf._directions()
    white = sf.principled_cos(L, V, (1.0, 1.0, 1.0), 0.0, 0.5, 1.5)
    assert np.isfinite(white).all() and (white >= 0).all()
    alb = sf.principled_albedo((0.8, 0.8, 0.8), 1.0, sf.VIEW_DEG, 1.5)
    assert (alb < 0.8 + 1e-9).all() and (alb > 0.5).all()


def test_directions_include_a_dense_ring_around_the_mirror():
    L, V, peak = sf._directions()
    assert peak.sum() > 0 and (~peak).sum() > 0
    # Every peak light's half vector with its view is within 30 degrees of the normal.
    h = L[peak] + V[peak]
    h /= np.linalg.norm(h, axis=1, keepdims=True)
    assert (np.degrees(np.arccos(np.clip(h[:, 2], -1, 1))) < 30.0).all()


def test_fit_recovers_a_red_paint_and_honours_tint():
    m = _paint()
    fit = sf.fit_standard(m)
    b = np.asarray(fit["base_color"])
    assert b[0] > 5 * b[1] and b[0] > 5 * b[2]          # red stays red
    assert 0.0 <= fit["metallic"] <= 1.0 and 0.02 <= fit["roughness"] <= 1.0
    assert fit["coat_weight"] == 1.0 and fit["coat_roughness"] == 0.0 and fit["coat_ior"] == 1.5
    assert math.isfinite(fit["de_median"]) and fit["de_median"] < 10
    tinted = sf.fit_standard(m, tint=(0.5, 0.5, 0.5))
    assert np.asarray(tinted["base_color"]).sum() < b.sum()


def test_coat_reflection_is_fitted_as_the_coat_weight_principled_uses():
    """AxF's Coat Reflection scales only the coat mirror; Principled's Coat Weight also sets
    how much the coat attenuates the base. Below 1 the fit sees the weaker attenuation and
    darkens the base to match the AxF paint; above 1 it is capped and reported."""
    m = _paint()
    full = sf.fit_standard(m)
    none = sf.fit_standard(m, coat_reflection=0.0)
    assert none["coat_weight"] == 0.0 and not none["coat_reflection_clamped"]
    L, V, _ = sf._directions()
    lum = np.array([0.2126, 0.7152, 0.0722])

    def mean_y(fit):
        return float((sf.principled_cos(L, V, fit["base_color"], fit["metallic"], fit["roughness"],
                                        fit["coat_ior"], fit["coat_weight"]) @ lum).mean())

    # Either way the baked base renders as bright as the AxF paint under its coat...
    assert abs(mean_y(none) / mean_y(full) - 1.0) < 0.03
    # ...while keeping the old base colour at weight 0 would render it brighter.
    stale = dict(full, coat_weight=0.0)
    assert mean_y(stale) / mean_y(full) > 1.03
    over = sf.fit_standard(m, coat_reflection=1.6)
    assert over["coat_weight"] == 1.0 and over["coat_reflection_clamped"] and over["coat_reflection"] == 1.6
    assert np.allclose(over["base_color"], full["base_color"])


def test_operator_contract():
    src = OPS.read_text(encoding="utf-8")
    tree = ast.parse(src)
    names = {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}
    assert {"MIXIE_OT_axf_bake_standard", "MIXIE_OT_axf_switch_material"} <= names
    # The fit runs off the main thread: a modal timer waits for it.
    assert "event_timer_add" in src and "RUNNING_MODAL" in src and "'UNDO'" in src
    bake = BAKE.read_text(encoding="utf-8")
    assert "threading.Thread" in bake
    # The AxF material taken out of the slots must survive a save.
    assert "use_fake_user = True" in bake


def _grain_source(seed=1, size=64):
    """A zero-mean sparkle image like a CarPaint2 flake bin, over its plain highlight."""
    rng = np.random.default_rng(seed)
    rel = rng.normal(-0.05, 0.02, (size, size, 3))
    bright = rng.random((size, size)) < 0.03
    rel[bright] = rng.uniform(0.5, 3.0, (int(bright.sum()), 1)) * np.array([0.8, 1.0, 1.0])
    rel -= rel.mean(axis=(0, 1))
    stats = {"bin_deg": 6.43, "ior": 1.5, "refractive": True,
             "bins": [{"theta_h": 3.2, "energy": 0.06, "plain_y": 0.5},
                      {"theta_h": 9.6, "energy": 0.05, "plain_y": 0.2},
                      {"theta_h": 16.1, "energy": 0.007, "plain_y": 0.05}]}
    return {"rel": rel.astype(np.float32), "stats": stats}


def test_flake_maps_keep_the_fitted_colour_and_tilt_only_the_twinkles():
    from mixar.modules.axf.core.flake_maps import maps_from_grain

    fit = {"base_color": [0.4, 0.45, 0.47], "metallic": 0.9, "roughness": 0.5}
    maps = maps_from_grain(_grain_source(), fit)
    assert np.allclose(maps["base"].mean(axis=(0, 1)), fit["base_color"], rtol=0.08)
    assert maps["base"].min() > 0.0                                   # no black texels
    assert 0.01 < maps["twinkle_share"] < 0.04
    n = maps["normal"] * 2 - 1
    assert np.allclose(np.linalg.norm(n, axis=-1), 1.0, atol=1e-5)
    tilted = n[..., 2] < 0.9999
    assert 0.005 < tilted.mean() < 0.04 and (maps["roughness"][tilted] < fit["roughness"]).all()


def test_tint_reaches_the_twinkles():
    """The AxF closure multiplies its flakes by Tint as well, so the sparkle texels of a
    tinted paint take the tinted hue, not the measured one."""
    from mixar.modules.axf.core.flake_maps import maps_from_grain

    fit = {"base_color": [0.1, 0.1, 0.4], "metallic": 0.9, "roughness": 0.5}
    plain = maps_from_grain(_grain_source(), fit)
    blue = maps_from_grain(_grain_source(), fit, tint=(0.2, 0.4, 1.0))
    h0, h1 = np.asarray(plain["hue"]), np.asarray(blue["hue"])
    assert h1[2] == 1.0 and h1[0] < 0.5 * h0[0] / h0[2]
    rel = np.asarray(_grain_source()["rel"], np.float64) @ np.array([0.2126, 0.7152, 0.0722])
    tw = rel >= np.quantile(rel, 1.0 - blue["twinkle_share"] + 1e-9)
    sparkle = blue["base"][tw]
    assert (sparkle[:, 2] >= sparkle[:, 0]).all()
    # Untwinkled texels are the fitted (already tinted) colour, unchanged by the tint here.
    assert np.allclose(plain["base"][~tw], blue["base"][~tw])
    bake = BAKE.read_text(encoding="utf-8")
    assert 'tint=job["tint"]' in bake and 'coat_reflection=job["coat_reflection"]' in bake


def test_import_keeps_the_grain_source_and_the_bake_reads_it():
    imp = (ROOT / "src/scripts/mixar/modules/axf/core/blender_import.py").read_text(encoding="utf-8")
    assert "flake_maps.grain_source" in imp and "C.PROP_FLAKE_GRAIN" in imp and "C.PROP_FLAKE_STATS" in imp
    bake = BAKE.read_text(encoding="utf-8")
    assert "C.PROP_FLAKE_GRAIN" in bake and "maps_from_grain" in bake and "add_bake_uvs" in bake
    flakes = (ROOT / "src/scripts/mixar/modules/axf/core/standard_flakes.py").read_text(encoding="utf-8")
    assert 'UV_NAME = "AxF_Flakes"' in flakes and '"sRGB" if key in srgb else "Non-Color"' in flakes


def test_paint_maps_have_stable_distinct_filenames_even_after_sanitizing(monkeypatch, tmp_path):
    import tempfile
    from mixar.modules.axf.core import standard_bake, standard_flakes

    monkeypatch.setitem(sys.modules, "OpenImageIO", MagicMock())
    monkeypatch.setattr(tempfile, "mkdtemp", lambda prefix: str(tmp_path / prefix))

    def names(name, source="same"):
        stem = standard_flakes.bake_stem(NS(name=name, get=lambda key, default: source))
        job = dict(stem=stem, grain=_grain_source(), flake_strength=1, tint=(1, 1, 1), tile_m=0.02,
                   coat=dict(rows=np.ones((2, 2, 3)), tile_m=(0.01, 0.01)), orange_peel=1)
        fit = dict(base_color=[0.4, 0.45, 0.47], metallic=0.9, roughness=0.5)
        standard_bake._write_maps(job, fit, True)
        paths = [fit["coat_map"], *fit["flake_maps"].values()]
        assert all(re.fullmatch(r"[a-zA-Z0-9_]+\.png", Path(p).name) for p in paths)
        return {Path(p).name.casefold() for p in paths}

    red = names("AxF Red")
    assert len(red) == 5 and all("red" in n for n in red)
    assert red == names("AxF Red")
    assert red.isdisjoint(names("AxF Blue"))
    assert red.isdisjoint(names("AxF Red", "another scan"))
    for a, b in [("Red/Blue", "Red:Blue"), ("red", "Red"), ("赤", "青"), ("A" * 80, "A" * 80 + ".001")]:
        assert names(a).isdisjoint(names(b))


def test_packed_map_paths_match_and_rebake_keeps_other_materials(monkeypatch):
    import bpy
    from mixar.modules.axf.core import standard_flakes as sf

    class Image(dict):
        def pack(self):
            self.packed_files = [NS(filepath=self.filepath_raw)]

    class Images(list):
        def load(self, path, check_existing):
            image = Image()
            image.colorspace_settings = NS()
            image.filepath_raw = path
            self.append(image)
            return image

    images = Images()
    monkeypatch.setattr(bpy.data, "images", images)
    for name in ("Red", "Blue"):
        image = sf.load_images({"base": f"/private/artist/{name}_base.png"}, name)["base"]
        assert image.name == f"{name}_base.png"
        assert image.filepath_raw == image.packed_files[0].filepath == f"//{name}_base.png"
        assert image[sf.PROP_BAKED_IMAGE] == name
    sf.remove_old_images("Red")
    assert [i[sf.PROP_BAKED_IMAGE] for i in images] == ["Blue"]
