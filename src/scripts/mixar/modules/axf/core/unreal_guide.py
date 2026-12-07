# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""README.txt for an Unreal texture set: how to build the material from the maps by hand.
English, like the rest of an exported file (pure Python)."""

from __future__ import annotations


def _uv_line(entry: dict) -> str:
    if entry["constant"]:
        return "any UV channel (one value everywhere)"
    if not entry["uv_map"]:
        return "the mesh's first UV channel (0)"
    chans = entry["uv_channel"]
    where = ", ".join(f"{mesh}: {idx}" for mesh, idx in sorted(chans.items())) or "not found on the meshes"
    return f'UV map "{entry["uv_map"]}" -> UV channel {where}'


def guide_text(manifest: dict) -> str:
    car = manifest["kind"] == "car_paint"
    st = manifest["stats"]
    lines = [
        f"Unreal texture set for {manifest['material']}",
        "Made by Mixar (Export Texture Set for Unreal) from the baked standard material.",
        "",
        "1. Import",
        "   - Import the mesh (FBX or USD) and the PNG files in this folder.",
        "   - Keep every UV channel the mesh carries: the maps read the AxF UV maps, not UV 0.",
        "   - On each texture set sRGB and Compression as listed below.",
        "",
        "2. Material",
        f"   - Shading Model: {manifest['shading_model']}.",
    ]
    if car:
        lines += [
            "   - Project Settings > Engine > Rendering > Materials: turn on",
            "     \"Clear Coat Enable Second Normal\" (r.ClearCoatNormal=1), restart the editor.",
            "   - In the Clear Coat model the Normal pin is the clear coat; the paint and its",
            "     flakes use a ClearCoatNormalCustomOutput node (Clear Coat Bottom Normal).",
        ]
    lines += [
        "   - One Texture Sample per map. Set its Const Coordinate to the UV channel listed",
        "     and its Sampler Type as listed (a Masks texture must use the Masks sampler).",
        "   - ORM, Specular and ClearCoat pack several values: wire each channel as listed.",
        "",
        "3. Maps",
    ]
    for e in manifest["maps"]:
        lines += [
            f"   {e['file']}",
            f"      -> {e['pin']}",
            f"      sRGB {'on' if e['srgb'] else 'off'}, Compression {e['compression']}, "
            f"Sampler Type {e.get('sampler', 'Color')}",
            f"      {_uv_line(e)}",
        ]
    lines += ["", "4. What changes in Unreal"]
    notes = [
        "Unreal's standard material has no colour shift with viewing angle and no angle-dependent "
        "flake sparkle; both stay in Mixar's AxF material.",
        "Base colour already includes the dimming Mixar's material applies to the diffuse under "
        f"its specular layer, which Unreal does not apply (mean factor {st.get('base_scale', 1.0):.3f}).",
    ]
    if st.get("specular_colour", 0.0) > 0.02:
        notes.append("Specular is grey in Unreal: the reflection's strength is kept per texel, its "
                     f"colour is not ({st['specular_colour'] * 100:.0f}% difference between its "
                     "strongest and weakest channel, on average weighted by reflection strength).")
    if st.get("specular_clipped", 0.0) > 0.0005:
        notes.append(f"{st['specular_clipped'] * 100:.1f}% of texels reflect more than Unreal's "
                     "Specular 1.0 (F0 0.08) allows and are clipped.")
    if car:
        if abs(st.get("coat_ior", 1.5) - 1.5) > 0.01:
            notes.append(f"Unreal's clear coat is fixed at IOR 1.5; this coat's IOR {st['coat_ior']:.3f} is "
                         f"folded into Clear Coat (x{st['coat_fold']:.3f})"
                         + (", clipped at 1." if st.get("coat_clipped") else "."))
    for n in notes:
        lines.append(f"   - {n}")
    lines.append("")
    return "\n".join(lines)
