# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Export an AxF car paint with the artist's edits on its node written into the file.

The packed original is copied to a new HDF5 file and only the data the edits change is
rewritten, so the result is still an ordinary CarPaint2 AxF:

- Flake Strength: the flake BTF patches are scaled (exact in any AxF reader).
- Tint (linear Rec.709): multiplies everything under the clear coat. Flakes: exact, as
  M^-1 diag(tint) M in the file's own flake colour space (M = stored RGB -> Rec.709).
  RGB colour tables: exact, per channel. Spectral tables: a smooth non-negative per-band
  multiplier fitted so the table's Rec.709 projection (D65, what Mixar renders) is
  tint x the original; a product of spectra does not commute exactly with their
  projection to three channels, so the fit's error is measured, and above
  SPECTRAL_TINT_P99 the table is written as RGB instead (exact in Mixar and in RGB
  readers; the spectral data is then gone, and the report says so).
- Orange Peel: the clear coat normal map's tilt is scaled, n' = normalise(s nx, s ny, nz),
  per texel (Mixar scales after bilinear filtering; the difference is below 1e-4).

What AxF cannot store is refused, never approximated silently: Coat Reflection and
Coat Roughness (CarPaint2's coat is a smooth dielectric defined by its IOR alone) and
any control driven by a link.

The instrument readings, example spectra and the vendor preview describe the original
paint, so the edited file drops them and records the edits under com.mixar metadata.
"""

from __future__ import annotations

import json

import numpy as np

from .cpa2_reader import (
    _find_rep,
    _pick_representation,
    _resource,
    read_cpa2,
)
from .payload import flake_rgb_matrix, spectral_to_rec709_matrix

# Node input -> (value meaning "as measured", storable in AxF).
CONTROLS = {
    "Tint": ((1.0, 1.0, 1.0), True),
    "Flake Strength": (1.0, True),
    "Orange Peel": (1.0, True),
    "Coat Reflection": (1.0, False),
    "Coat Roughness": (0.0, False),
}
SCAN_DEFAULTS = {
    "Diffuse Tint": (1.0, 1.0, 1.0),
    "Specular Tint": (1.0, 1.0, 1.0),
    "Roughness": 1.0,
    "Normal Strength": 1.0,
}
_EPS = 1e-6
SPECTRAL_TINT_P99 = 0.02   # above this relative error a spectral tint falls back to RGB
_DROP = ("com.xrite.Measurements", "ExampleReflectanceSpectra")
_DROP_RESOURCES = ("Measurements",)
_DROP_REP = ("com.xrite.PreviewImages", "com.xrite.PreviewImageParameters")


def _differs(value, default) -> bool:
    if isinstance(default, tuple):
        return any(abs(float(value[i]) - d) > _EPS for i, d in enumerate(default))
    return abs(float(value) - default) > _EPS


def scan_edits(mat) -> list[str]:
    """The original scan is the only SVBRDF export. Report any omitted artist controls."""
    from ..constants import SVBRDF_NODE_IDNAME

    changed = []
    for node in mat.node_tree.nodes if mat.node_tree else ():
        if node.bl_idname != SVBRDF_NODE_IDNAME:
            continue
        for name, default in SCAN_DEFAULTS.items():
            sock = node.inputs.get(name)
            if sock is not None and (sock.is_linked or _differs(sock.default_value, default)):
                if name not in changed:
                    changed.append(name)
    return changed


def node_edits(node) -> dict:
    """{control: value or 'linked'} for every control of one car paint node that is not
    as measured."""
    out = {}
    for name, (default, _storable) in CONTROLS.items():
        sock = node.inputs.get(name)
        if sock is None:
            continue
        if sock.is_linked:
            out[name] = "linked"
        elif _differs(sock.default_value, default):
            v = sock.default_value
            out[name] = tuple(round(float(v[i]), 6) for i in range(3)) if isinstance(default, tuple) \
                else round(float(v), 6)
    return out


def material_edits(mat, node_idname: str) -> tuple[dict, list[str]]:
    """(edits, problems) for a material: one set of edits shared by its car paint nodes.
    problems lists what cannot be written to AxF, in words for the user."""
    from mixar.modules.common.i18n import iface_

    nodes = [n for n in mat.node_tree.nodes if n.bl_idname == node_idname] if mat.node_tree else []
    per_node = [node_edits(n) for n in nodes]
    edits = per_node[0] if per_node else {}
    problems = []
    if any(e != edits for e in per_node[1:]):
        problems.append(iface_("Car paint nodes differ"))
    for name, value in edits.items():
        if value == "linked":
            problems.append(iface_("{name} is linked").format(name=iface_(name)))
        elif not CONTROLS[name][1]:
            problems.append(iface_("AxF cannot store {name}").format(name=iface_(name)))
    return edits, problems


def _smooth_basis(wavelengths, count=8):
    """count raised-cosine bumps spanning the table's wavelengths (bands, count)."""
    wl = np.asarray(wavelengths, np.float64)
    centres = np.linspace(wl[0], wl[-1], count)
    width = (wl[-1] - wl[0]) / (count - 1)
    x = np.clip((wl[:, None] - centres[None, :]) / width, -1.0, 1.0)
    return 0.5 * (1.0 + np.cos(np.pi * x))


def _nnls(A, b, iters=200):
    """Non-negative least squares (Lawson-Hanson active set), small problems only."""
    n = A.shape[1]
    x = np.zeros(n)
    passive = np.zeros(n, bool)
    for _ in range(iters):
        w = A.T @ (b - A @ x)
        if passive.all() or w[~passive].max(initial=0.0) <= 1e-12:
            break
        j = np.argmax(np.where(passive, -np.inf, w))
        passive[j] = True
        while True:
            z = np.zeros(n)
            z[passive] = np.linalg.lstsq(A[:, passive], b, rcond=None)[0]
            if (z[passive] > 0).all():
                x = z
                break
            neg = passive & (z <= 0)
            alpha = np.min(x[neg] / np.maximum(x[neg] - z[neg], 1e-300))
            x = x + alpha * (z - x)
            passive &= x > 1e-12
    return x


def fit_spectral_tint(table, wavelengths, tint):
    """Smooth non-negative per-band multiplier s so that (T * s) @ P is closest to
    tint * (T @ P) over the table's texels (P = spectral -> Rec.709 under D65), error
    relative to each texel's luminance. Returns (s, report)."""
    T = np.asarray(table, np.float64).reshape(-1, table.shape[-1])
    P = spectral_to_rec709_matrix(wavelengths)                    # (bands, 3)
    rgb = T @ P
    lum = rgb @ np.array([0.2126, 0.7152, 0.0722])
    keep = lum > lum.max() * 1e-4
    T, rgb, lum = T[keep], rgb[keep], lum[keep]
    w = 1.0 / lum
    B = _smooth_basis(wavelengths)
    A = np.stack([((T * B[:, j]) @ P * w[:, None]).ravel() for j in range(B.shape[1])], axis=1)
    target = (rgb * np.asarray(tint)[None, :] * w[:, None]).ravel()
    # Many multipliers can match a table whose spectra vary little; a weak pull toward
    # the flat multiplier of the tint's luminance (the bumps sum to 1) picks the plainest.
    flat = float(np.dot(tint, [0.2126, 0.7152, 0.0722]))
    lam = 1e-4 * np.trace(A.T @ A) / A.shape[1]
    k = A.shape[1]
    A = np.vstack([A, np.sqrt(lam) * np.eye(k)])
    target = np.concatenate([target, np.sqrt(lam) * np.full(k, flat)])
    coef = _nnls(A, target)
    s = B @ coef
    got = (T * s) @ P
    want = rgb * np.asarray(tint)[None, :]
    rel = np.abs(got - want) / np.maximum(lum[:, None], 1e-12)
    return s, {"median_rel": float(np.median(rel)), "p99_rel": float(np.percentile(rel, 99)),
               "max_rel": float(rel.max())}


def _write(ds, data):
    """Write data into ds in its stored type (AxF stores half floats as uint16)."""
    if ds.attrs.get("axf.datatype") in (b"half", "half"):
        ds[...] = np.asarray(data, np.float32).astype(np.float16).view(np.uint16)
    else:
        ds[...] = np.asarray(data, ds.dtype)


def _read(ds):
    data = ds[()]
    if ds.attrs.get("axf.datatype") in (b"half", "half"):
        data = data.view(np.float16)
    return np.asarray(data, np.float64)


def write_edited_axf(source_path: str, out_path: str, edits: dict, *, note: str = "") -> dict:
    """Copy source_path to out_path with edits (node_edits()) written into the data.
    Returns a report of what was written and how exact it is."""
    import h5py

    bad = [k for k, v in edits.items() if v == "linked" or not CONTROLS[k][1]]
    if bad:
        raise ValueError("Cannot write to AxF: " + ", ".join(bad))
    m = read_cpa2(source_path, load_flakes=False)
    tint = np.asarray(edits.get("Tint", (1.0, 1.0, 1.0)), np.float64)
    strength = float(edits.get("Flake Strength", 1.0))
    peel = float(edits.get("Orange Peel", 1.0))
    report = {"written": sorted(edits), "exact": True, "dropped": []}

    with h5py.File(source_path, "r") as src, h5py.File(out_path, "w") as dst:
        for k, v in src.attrs.items():
            dst.attrs[k] = v
        for key in src:
            src.copy(src[key], dst, name=key)
        mat = dst["com.xrite.Materials"][m["name"]]
        for key in _DROP:
            if key in mat:
                del mat[key]
                report["dropped"].append(key)
        res = mat["com.xrite.Resources"]
        for key in _DROP_RESOURCES:
            if key in res:
                del res[key]
        root = _pick_representation(mat)
        for key in _DROP_REP:
            if key in root:
                del root[key]
                report["dropped"].append(key)

        if np.any(np.abs(tint - 1.0) > _EPS):
            tab = _find_rep(root, "com.xrite.TabulatedBrdf")
            ds = _resource(mat, tab["com.xrite.Resources/Data"])[0]["Data"]
            table = _read(ds)
            rgb_table = False
            if m["table_space"] == "spectral":
                s, fit = fit_spectral_tint(table, m["wavelengths"], tint)
                report["tint_fit"] = fit
                if fit["p99_rel"] <= SPECTRAL_TINT_P99:
                    _write(ds, table * s)
                    report.update({"tint_table": "spectral multiplier", "exact": False})
                else:
                    rgb_table = True
            else:
                _write(ds, table * tint)
                report["tint_table"] = "exact (RGB table)"
            if rgb_table:
                # Rec.709 under D65 = what Mixar renders; stored as an RGB (sRGB,E) table,
                # which Mixar and X-Rite's SDK use as linear sRGB unchanged.
                rgb = table @ spectral_to_rec709_matrix(m["wavelengths"]) * tint
                grp = ds.parent
                attrs = dict(ds.attrs)
                del grp["Data"]
                new_ds = grp.create_dataset("Data", data=rgb.astype(np.float32))
                for k, v in attrs.items():
                    new_ds.attrs[k] = v
                if "ColorSpec" in grp:
                    del grp["ColorSpec"]
                grp.create_dataset("ColorSpec", data=np.bytes_("$(COLORSPECS)/sRGB,E"))
                report.update({"tint_table": "converted to RGB (spectral fit off by "
                               f"{fit['p99_rel']:.1%} at the 99th percentile)"})
                to_rgb_file = True
            else:
                to_rgb_file = False
        else:
            to_rgb_file = False

        flakes = _find_rep(root, "com.xrite.FlakesBtf")
        if flakes is not None and (strength != 1.0 or np.any(np.abs(tint - 1.0) > _EPS)):
            M = flake_rgb_matrix(m)                                   # 709 = M @ stored
            if to_rgb_file:   # an RGB file reads its flakes as Rec.709 (identity matrix)
                X = np.diag(tint) @ M * strength
            else:
                X = np.linalg.inv(M) @ np.diag(tint) @ M * strength    # stored -> stored
            for g in _resource(mat, flakes["com.xrite.Resources/Data"]):
                rgb = _read(g["Data"])
                _write(g["Data"], rgb @ X.T)

        if abs(peel - 1.0) > _EPS:
            coat_res = root["com.xrite.Resources"] if "com.xrite.Resources" in root else None
            if coat_res is None or "Normal" not in coat_res:
                report["orange_peel"] = "no coat normal map in this file (nothing to scale)"
            else:
                ds = _resource(mat, root["com.xrite.Resources/Normal"])[0]["Data"]
                n = _read(ds)
                n = np.concatenate([n[..., :2] * peel, n[..., 2:]], axis=-1)
                n /= np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-12)
                _write(ds, n)
                report["orange_peel"] = "scaled"

        md = mat.require_group("com.xrite.MetaData")
        mx = md.require_group("com.mixar")
        mx.attrs["axf.type"] = "com.xrite.MetaData"
        mx.create_dataset("EditedFrom", data=np.bytes_(m["name"]))
        mx.create_dataset("Edits", data=np.bytes_(json.dumps(edits)))
        mx.create_dataset("Note", data=np.bytes_(note or "Edited in Mixar: not a measurement. "
                                                 "Instrument readings and preview removed."))
    return report


def export_with_edits(material, filepath: str, node_idname: str) -> dict:
    """Write material's packed original to filepath with its node edits applied
    (raises ValueError when an edit cannot be stored in AxF)."""
    import os
    import tempfile

    from .blender_import import export_axf

    edits, problems = material_edits(material, node_idname)
    if problems:
        raise ValueError("; ".join(problems))
    folder = os.path.dirname(os.path.abspath(filepath)) or None
    fd, original = tempfile.mkstemp(suffix=".axf", dir=folder)
    os.close(fd)
    try:
        export_axf(material, original)
        return write_edited_axf(original, filepath, edits)
    finally:
        os.remove(original)
