# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Detect a cold Apple Metal surface kernel in the preview worker only.

Cycles builds a generic surface shader even for simple geometry. Its first
compilation can outlast a preview request. A missing archive lets Auto render
that preview on the CPU. We cannot validate the version hash here, so any
existing archive, unknown device or unreadable directory keeps the GPU.
"""

import os
import re
import sys


def _missing_surface(device_name: str) -> bool:
    # Match Cycles util/path.cpp and device/metal/kernel.mm. Inspect only
    # this device's generic surface directory, never the whole shader cache.
    base = os.environ.get("XDG_CACHE_HOME")
    if base is None and "HOME" in os.environ:
        base = os.path.join(os.environ["HOME"], ".cache")
    # MetalInfo::get_device_name adds the core count to the Cycles display
    # name. The cache key uses MTLDevice.name without that suffix.
    match = re.fullmatch(r"(Apple [A-Za-z0-9 ]+)(?: \(GPU(?: - [0-9]+ cores)?\))?", device_name)
    if not base or not os.path.isabs(base) or not match:
        return False
    device = match[1].replace(" ", "_")
    folder = os.path.join(base, "cycles", "kernels", device,
                          "integrator_shade_surface", "PSO_GENERIC")
    try:
        with os.scandir(folder) as files:
            return not any(entry.name.endswith(".bin") for entry in files)
    except FileNotFoundError:
        return True
    except OSError:
        return False


def cold_preview(params: dict) -> bool:
    """Recheck every job so a GPU render elsewhere warms this worker too."""
    if sys.platform != "darwin" or params.get("use_gpu") is not True:
        return False
    inspection = params.get("inspection")
    if inspection is not None:
        if inspection.get("shading", "material") != "material":
            return False
    elif str(params.get("engine", "")).strip().lower() not in {"auto", "cycles"}:
        return False

    from mixar.modules.space_mixie_chat.core import render_device

    try:
        prefs = render_device._cycles_preferences()
        if getattr(prefs, "compute_device_type", None) != "METAL":
            return False
        devices = render_device._enabled_devices(prefs)
        return len(devices) == 1 and _missing_surface(devices[0].name)
    except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
        return False
