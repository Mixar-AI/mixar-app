# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Virtual thetaI flake slices (CarPaint2 flake BTF with NumThetaI < NumThetaF).

Such a file samples the flakes' angular "lifetime" on the finer thetaF grid but stores
only NumThetaI thetaI slices. As X-Rite's decoder does, both angles are binned on the
NumThetaF grid; each virtual thetaI bin d reads the stored row floor(d * NumThetaI /
NumThetaF), with the patch shifted by a fixed per-bin offset, and the patch coordinates
transposed once for each odd bin among the two bins of the bilinear lookup.

The offsets are X-Rite's (the AxF Viewer's CarPaint2 shader), used with X-Rite's
permission (2026-12-01) so virtual slices match their decoder. The Cycles kernel
(bsdf_axf_carpaint.h) and the EEVEE library (gpu_shader_material_axf_carpaint_lib) carry
the same table: keep all three identical.
"""

from __future__ import annotations

import numpy as np

# X-Rite's per-bin offsets in patch units: bin d uses (OFFSETS[2d], OFFSETS[2d + 1]).
OFFSETS = (
    0.2337269590, 0.8823386898, 0.4845325205, 0.0793774467, 0.6743741046, 0.0815177151,
    0.5103206574, 0.7493742577, 0.6765019501, 0.5858515895, 0.0373273249, 0.4188504931,
    0.7854632330, 0.9488897296, 0.1448225946, 0.9828116549, 0.0047927115, 0.0781099496,
    0.5575552718, 0.7600885410, 0.8365820088, 0.5743565992, 0.6763516161, 0.9535674100,
    0.7144283275, 0.7809197600, 0.3316376986, 0.2921663784, 0.2858876519, 0.6901584751,
    0.8054559712, 0.0602198739, 0.0967901990, 0.5744455272, 0.7029143193, 0.3614076419,
    0.6103174857, 0.4013194986, 0.4869231275, 0.3439596611, 0.0400759245, 0.7565069224,
    0.2502401785, 0.0326807241, 0.0697596838, 0.2420899525, 0.1016969505, 0.9291968916,
    0.7175966725, 0.1885724865, 0.2433946687, 0.7560654553, 0.3379812734, 0.5997581410,
    0.3887638151, 0.0653319398, 0.8621750481, 0.6569763640, 0.6222405320, 0.0815121105,
    0.8334355493, 0.2661713284, 0.5374210835, 0.5589914055, 0.2289622442, 0.0384152664,
    0.9767260679, 0.3283991470, 0.3867797853, 0.4430296545, 0.9824470867, 0.5148291621,
    0.3722282434, 0.1419718671, 0.7082816823, 0.0911295516, 0.7703833607, 0.9127773987,
    0.1744316441, 0.9608299486, 0.3328830506, 0.9878704079, 0.7767569639, 0.5663943231,
    0.1387123362, 0.4696124549, 0.1906680432, 0.6614293796, 0.7996986034, 0.9558977788,
)
PAIRS = len(OFFSETS) // 2          # bins beyond this wrap (X-Rite's viewer reads out of range)


def is_virtual(m: dict) -> bool:
    ni, nf = int(m.get("num_theta_i") or 0), int(m.get("num_theta_f") or 0)
    return 0 < ni < nf


def stored_row(m: dict, d: int) -> int:
    """The stored thetaI row that virtual bin d (on the NumThetaF grid) reads."""
    if not is_virtual(m):
        return d
    return (d * int(m["num_theta_i"])) // int(m["num_theta_f"])


def offset(d: int) -> tuple[float, float]:
    """Bin d's patch offset (u, v) in patch units."""
    k = d % PAIRS
    return OFFSETS[2 * k], OFFSETS[2 * k + 1]


def virtual_rows(m: dict, stored_rows: int) -> int:
    """How many virtual bins read a stored row (bins past the last stored row read none)."""
    if not is_virtual(m):
        return stored_rows
    d = 0
    while stored_row(m, d) < stored_rows:
        d += 1
    return d


def shifted_patch(patch: np.ndarray, d: int, transpose: bool) -> np.ndarray:
    """A stored patch (rows = v, cols = u, ...) as virtual bin d sees it: coordinates
    transposed if asked, then shifted by the bin's offset (wrapping, nearest texel)."""
    # A non-square patch keeps its shape (tiles are stacked): the renderers transpose the
    # coordinates, not the image, so only square patches can be shown transposed here.
    p = np.swapaxes(patch, 0, 1) if transpose and patch.shape[0] == patch.shape[1] else patch
    rows, cols = p.shape[:2]
    ou, ov = offset(d)
    # A lookup at (u + ou, v + ov) reads texel (v + ov, u + ou): roll by minus the offset.
    return np.roll(p, (-int(round(ov * rows)) % rows, -int(round(ou * cols)) % cols), axis=(0, 1))
