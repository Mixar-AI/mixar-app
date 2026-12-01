# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Make an SVBRDF scan tileable: the Pantora interior scans are plain 12 x 9 mm crops, so
their opposite edges are as unrelated as any two lines of the texture and a repeat shows
a break every tile.

Every map (diffuse, specular, lobes, normal, lobe angle) gets the same edit, so a texel
stays one measured texel:
0. flatten the slow drift across the scan (5-15 % brightness from one side to the other,
   up to 56 %, and a slow tilt of the normals: uneven lighting or a sample not lying
   flat), which repeated per tile shows as light and dark bands: the colours are divided
   by their slow brightness (a quadratic surface fitted over the scan) relative to the
   mean, and the slow tilt is taken out of the normals the same way. The local contrast
   drifts too (the leather's relief is 25 % weaker on one side), so colour contrast and
   relief strength are evened out to the scan's average, by at most 0.7-1.4x; the grain
   itself (where each bump is) is kept as scanned;
1. shift by half a tile each way: the outer edges become neighbouring lines of the scan
   (seamless) and the break moves to a cross in the middle;
2. cover the vertical break with a band of columns from elsewhere in the scan, chosen
   where it best matches both sides, joined along the minimum-difference path through
   each overlap (image quilting, Efros & Freeman 2001), with a 3-texel ramp across the
   cut so a ridge the path crosses tapers instead of stopping on a line; only those
   texels mix, the rest of the grain is copied unchanged;
3. the same for the horizontal break with a band of rows.
The tile keeps its pixel count and its size in mm; only texels inside the two bands move."""

import numpy as np

MAP_KEYS = ("diffuse", "specular", "lobes", "normal", "angle")
SKIP_BELOW = 1.3        # wrap step / typical step: already tiles well enough
BAND = 16               # half band = size / BAND (30 of 480 columns: ~21% of texels move)
OVERLAP = 2             # overlap = half band / OVERLAP (room for the cut to dodge ridges)
FEATHER = 3.0           # texels of ramp across each cut (only texels next to a cut mix)


CONTRAST_CLAMP = (0.7, 1.4)   # how far local contrast may be evened out


def _smooth(a: np.ndarray) -> np.ndarray:
    """The slow part of (H, W[, C]): a least-squares quadratic surface in x and y. A fit
    has no edge bias (a blur with mirrored edges flattens a ramp exactly where the tiles
    meet) and a scan's lighting drift is this smooth."""
    h, w = a.shape[:2]
    y, x = np.meshgrid(np.linspace(-1, 1, h), np.linspace(-1, 1, w), indexing="ij")
    basis = np.stack([np.ones_like(x), x, y, x * x, x * y, y * y], -1).reshape(-1, 6)
    flat = a.reshape(h * w, -1).astype(np.float64)
    step = max(1, (h * w) // 40000)                     # a fit needs no every texel
    coef, *_ = np.linalg.lstsq(basis[::step], flat[::step], rcond=None)
    return (basis @ coef).reshape(a.shape)


def flatten(maps: dict) -> dict:
    """Take the slow drift out of the maps in place; returns how much there was."""
    info = {}
    for k in ("diffuse", "specular"):
        a = maps.get(k)
        if a is None:
            continue
        lum = np.asarray(a, np.float64).mean(-1)
        mean = lum.mean()
        if mean <= 1e-12:
            continue
        low = _smooth(lum)
        gain = mean / np.maximum(low, mean * 1e-3)
        flat = lum * gain
        det = flat - mean                                   # even out the local contrast too
        local = np.sqrt(np.maximum(_smooth(det ** 2), 1e-24))
        g = np.clip(det.std() / local, *CONTRAST_CLAMP)
        target = mean + det * g
        gain = gain * np.where(flat > 1e-12, target / np.maximum(flat, 1e-12), 1.0)
        maps[k] = (a * np.clip(gain, 0.0, None)[..., None]).astype(a.dtype)
        info[k + "_drift"] = float((low.max() - low.min()) / mean)
        info[k + "_contrast_range"] = [float(g.min()), float(g.max())]
    n = maps.get("normal")
    if n is not None:
        n64 = np.asarray(n, np.float64)
        centre = n64[..., :2].mean((0, 1))
        tilt = _smooth(n64[..., :2]) - centre
        det = n64[..., :2] - tilt - centre                  # relief, without the slow tilt
        local = np.sqrt(np.maximum(_smooth((det ** 2).sum(-1)), 1e-24))
        g = np.clip(np.sqrt((det ** 2).sum(-1).mean()) / local, *CONTRAST_CLAMP)
        xy = centre + det * g[..., None]
        z = np.sqrt(np.clip(1.0 - (xy ** 2).sum(-1), 1e-6, None))
        maps["normal"] = np.concatenate([xy, z[..., None]], -1).astype(n.dtype)
        info["normal_tilt"] = float(np.abs(tilt).max())
        info["normal_relief_range"] = [float(g.min()), float(g.max())]
    return info


def _features(maps: dict) -> np.ndarray:
    """(H, W, C): every channel of every map, scaled to unit spread so none dominates."""
    chans = []
    for k in MAP_KEYS:
        a = maps.get(k)
        if a is None:
            continue
        a = np.asarray(a, np.float64)
        a = a.reshape(a.shape[0], a.shape[1], -1)
        sd = a.reshape(-1, a.shape[2]).std(0)
        chans.append(a / np.where(sd > 1e-12, sd, 1.0))
    return np.concatenate(chans, axis=2)


def _line_steps(feat: np.ndarray) -> np.ndarray:
    """Mean difference across every column boundary, the wrap (last -> first) included."""
    return np.abs(np.roll(feat, -1, axis=1) - feat).mean(axis=(0, 2))


def edge_ratio(feat: np.ndarray) -> tuple:
    """(across columns, across rows): the wrap boundary's step over the median step."""
    out = []
    for f in (feat, feat.transpose(1, 0, 2)):
        s = _line_steps(f)
        out.append(float(s[-1] / max(np.median(s), 1e-12)))
    return tuple(out)


def worst_ratio(feat: np.ndarray) -> tuple:
    """(columns, rows): the largest step at any boundary, wrap included, over the median."""
    out = []
    for f in (feat, feat.transpose(1, 0, 2)):
        s = _line_steps(f)
        out.append(float(s.max() / max(np.median(s), 1e-12)))
    return tuple(out)


def _min_cut(err: np.ndarray) -> np.ndarray:
    """Per row, the column of the minimum-cost top-to-bottom path through err (H, O),
    moving at most one column per row."""
    h, o = err.shape
    cost = err.copy()
    back = np.zeros((h, o), np.int64)
    idx = np.arange(o)
    for i in range(1, h):
        prev = cost[i - 1]
        cand = np.stack([np.r_[np.inf, prev[:-1]], prev, np.r_[prev[1:], np.inf]])
        k = cand.argmin(0)
        back[i] = idx + k - 1
        cost[i] += cand[k, idx]
    path = np.empty(h, np.int64)
    path[-1] = int(cost[-1].argmin())
    for i in range(h - 1, 0, -1):
        path[i - 1] = back[i, path[i]]
    return path


def _cover_columns(maps: dict, feat: np.ndarray, c: int):
    """Cover the break between columns c-1 and c with a band from elsewhere. Edits maps
    and feat in place; returns (source column, texels replaced)."""
    h, w = feat.shape[:2]
    half = max(w // BAND, 4)
    ov = max(half // OVERLAP, 2)
    lo, hi = c - half, c + half                    # the band [lo, hi) straddles the break
    width = hi - lo
    left_t, right_t = feat[:, lo:lo + ov], feat[:, hi - ov:hi]
    best, src = np.inf, None
    for s in range(0, w - width + 1):              # sources that do not cross the break
        if s < c < s + width:
            continue
        e = (((feat[:, s:s + ov] - left_t) ** 2).sum()
             + ((feat[:, s + width - ov:s + width] - right_t) ** 2).sum())
        if e < best:
            best, src = e, s
    if src is None:
        return None, 0
    patch = feat[:, src:src + width]
    cut_l = _min_cut(((patch[:, :ov] - left_t) ** 2).sum(2))
    cut_r = _min_cut(((patch[:, width - ov:] - right_t) ** 2).sum(2))
    cols = np.arange(width)[None, :].astype(np.float64)
    # Patch weight: 1 between the two cuts, a FEATHER-texel ramp across each cut, so a ridge
    # cut by the path tapers into its neighbour instead of stopping on a line.
    wl = np.clip((cols - cut_l[:, None]) / FEATHER + 0.5, 0.0, 1.0)
    wr = np.clip(((width - ov + cut_r)[:, None] - cols) / FEATHER + 0.5, 0.0, 1.0)
    wgt = np.minimum(wl, wr)
    for k, a in list(maps.items()) + [("_feat", feat)]:
        region = a[:, lo:hi]
        src_block = a[:, src:src + width].copy()
        wk = wgt.reshape(wgt.shape + (1,) * (a.ndim - 2))
        region[...] = region * (1.0 - wk) + src_block * wk
        if k == "normal":                                   # blended normals: unit length again
            region /= np.maximum(np.linalg.norm(region, axis=-1, keepdims=True), 1e-12)
    use = wgt > 0.5
    return src, int(use.sum())


def make_tileable(m: dict) -> tuple:
    """Return (m with tileable maps, info). m is not modified. info: before/after edge
    ratios (1 = no break), the band sources and how many texels were replaced, or
    {"skipped": reason}."""
    maps = {k: np.array(m[k], copy=True) for k in MAP_KEYS if m.get(k) is not None}
    before = edge_ratio(_features(maps))
    if max(before) < SKIP_BELOW:
        return m, {"skipped": "already_tileable", "edge_before": before}
    flat = flatten(maps)
    feat = _features(maps)
    h, w = feat.shape[:2]
    dy, dx = h // 2, w // 2
    for k in maps:
        maps[k] = np.ascontiguousarray(np.roll(maps[k], (-dy, -dx), axis=(0, 1)))
    feat = np.roll(feat, (-dy, -dx), axis=(0, 1))
    col_src, n_col = _cover_columns(maps, feat, w - dx)
    # Rows: the same on transposed views (writes go through to the arrays).
    maps_t = {k: a.swapaxes(0, 1) for k, a in maps.items()}
    row_src, n_row = _cover_columns(maps_t, feat.swapaxes(0, 1), h - dy)
    out = dict(m)
    out.update(maps)
    info = {"edge_before": before, "worst_before": worst_ratio(_features({k: m[k] for k in maps})),
            "worst_after": worst_ratio(_features(maps)), "shift": [dx, dy],
            "column_band_source": col_src, "row_band_source": row_src,
            "texels_replaced": n_col + n_row, "texels": h * w, "flatten": flat}
    return out, info
