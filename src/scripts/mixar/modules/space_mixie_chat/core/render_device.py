# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Discover usable Cycles GPUs once; render jobs only read the result.

The bootstrap pass configures Cycles preferences and fresh-scene defaults.
Preview jobs may temporarily select GPU, but never discover devices or write
preferences (see docs/render-job-contract.md). No supported device means CPU.
"""

import os
import sys

import bpy

from ....config.logging_config import get_logger
from mixar.modules.common.render_coordinator import core as render_slot

logger = get_logger(__name__)

# Best first: OptiX beats CUDA on the same NVIDIA card, and a machine only ever
# has one of METAL / HIP / ONEAPI to offer.
DEVICE_TYPES = ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL")
PREFERENCE = "default_render_device"

# The startup pass is once per session: the enabled flags live in the user's
# Preferences and survive, so a second pass would only re-write what is there.
_startup_done = False
# Cycles retains stale preference entries for disconnected GPUs.
_discovered_devices = {}
# Whether this build ships precompiled HIP kernels; None until first checked.
_hip_kernels = None


def preference() -> str:
    """``AUTO`` | ``GPU`` | ``CPU`` — the user's choice, AUTO when unreadable."""
    try:
        prefs = getattr(bpy.context.scene, "mixar_paint_preferences", None)
        value = str(getattr(prefs, PREFERENCE, "") or "").upper()
    except Exception:
        return "AUTO"
    return value if value in ("AUTO", "GPU", "CPU") else "AUTO"


def _cycles_preferences():
    """The Cycles add-on preferences, or None when Cycles is not loaded."""
    addon = bpy.context.preferences.addons.get("cycles")
    return getattr(addon, "preferences", None) if addon is not None else None


def hip_kernels_shipped() -> bool:
    """Does this build carry precompiled Cycles HIP kernels?

    Cycles lists an AMD card under HIP whether or not a kernel exists for it,
    then fails the render with "HIP binary kernel for this graphics card
    compute capability (…) not found". Builds configured without
    ``WITH_CYCLES_HIP_BINARIES`` ship none, so HIP is not a usable backend.
    """
    global _hip_kernels
    if _hip_kernels is None:
        _hip_kernels = False
        try:
            cycles = sys.modules.get("cycles")
            lib = os.path.join(os.path.dirname(cycles.__file__), "lib")
            _hip_kernels = any(name.startswith("kernel_gfx") for name in os.listdir(lib))
        except Exception:
            pass
    return _hip_kernels


def _usable_type(kind: str) -> bool:
    return kind in DEVICE_TYPES and (kind != "HIP" or hip_kernels_shipped())


def _enabled_devices(cycles_prefs) -> list:
    """Enabled devices belonging to the selected backend and live inventory."""
    devices = []
    chosen = str(getattr(cycles_prefs, "compute_device_type", "NONE"))
    if not _usable_type(chosen):
        return devices
    live_ids = _discovered_devices.get(chosen)
    for device in getattr(cycles_prefs, "devices", ()) or ():
        if (chosen in DEVICE_TYPES and device.type == chosen and device.use
                and (live_ids is None or device.id in live_ids)):
            devices.append(device)
    return devices


def gpu_enabled() -> bool:
    """Is a compute device switched on right now? A pure read, no writes."""
    try:
        cycles_prefs = _cycles_preferences()
        if cycles_prefs is None:
            return False
        if str(getattr(cycles_prefs, "compute_device_type", "NONE")) == "NONE":
            return False
        return bool(_enabled_devices(cycles_prefs))
    except Exception:
        return False


def uses_display_gpu() -> bool:
    """Only trust graphics memory statistics for a matching single device."""
    try:
        import gpu
        devices = _enabled_devices(_cycles_preferences())
        return (len(devices) == 1 and bool(devices[0].name)
                and devices[0].name == gpu.platform.renderer_get())
    except (ImportError, AttributeError, RuntimeError):
        return False


def use_gpu() -> bool:
    """May a Cycles job set ``scene.cycles.device = 'GPU'``?

    Both halves must hold: the preference allows it (AUTO or GPU) and a device
    is actually enabled. This is what `preview_render` calls.
    """
    return preference() != "CPU" and gpu_enabled()


def enable_gpu_device(force: bool = False) -> str:
    """Turn the machine's compute device on in Cycles' Preferences, once.

    Returns the ``compute_device_type`` in force afterwards, or ``""`` when
    nothing was enabled (CPU preference, no Cycles, no device, or a render was
    running and the pass was skipped). Safe to call repeatedly.
    """
    global _startup_done
    if _startup_done and not force:
        return ""
    if preference() == "CPU":
        _startup_done = True
        return ""
    try:
        # Never write Preferences under a running render: the job reads them.
        if bpy.app.is_job_running("RENDER") or render_slot.busy():
            return ""
        cycles_prefs = _cycles_preferences()
        if cycles_prefs is None:
            return ""

        current = str(getattr(cycles_prefs, "compute_device_type", "NONE") or "NONE")
        available = _available_types(cycles_prefs)
        if current not in available:
            _discovered_devices[current] = set()
        # A configured backend wins when it has hardware. The enum describes
        # build support, not installed GPUs: OptiX can exist on an AMD machine.
        candidates = dict.fromkeys((current, *DEVICE_TYPES))
        for chosen in candidates:
            if chosen not in available or not _usable_type(chosen):
                continue
            try:
                devices = cycles_prefs.get_devices_for_type(chosen)
                devices = [device for device in devices if device.type == chosen]
                _discovered_devices[chosen] = {device.id for device in devices}
            except Exception as exc:
                _discovered_devices[chosen] = set()
                logger.debug("Cycles %s device discovery failed: %s", chosen, exc)
                continue
            if not devices:
                continue
            # Only select a backend AFTER discovering a real device. Querying
            # one backend avoids get_devices() probing every installed driver.
            cycles_prefs.compute_device_type = chosen
            for device in devices:
                device.use = True
            _startup_done = True
            logger.info("Cycles compute device: %s (%d device(s))", chosen, len(devices))
            return chosen
        if current == "HIP" and not hip_kernels_shipped():
            # A HIP backend without kernels errors on every GPU render; with
            # no compute device Cycles renders "GPU Compute" scenes on the CPU.
            cycles_prefs.compute_device_type = "NONE"
            logger.info("No Cycles HIP kernels in this build; HIP disabled, renders use the CPU")
        _startup_done = True
        logger.debug("No Cycles GPU available; renders stay on the CPU")
        return ""
    except Exception as exc:
        # A machine without a GPU, a Cycles build without the backend, a
        # read-only preferences file — all of it just means CPU.
        logger.debug("Could not enable a Cycles compute device (%s); staying on the CPU", exc)
        _startup_done = True
        return ""


def _available_types(cycles_prefs) -> set:
    """The backends this build offers, from the RNA enum of the preference."""
    try:
        # Cycles uses a dynamic EnumProperty; RNA enum_items can be empty.
        if hasattr(cycles_prefs, "get_device_types"):
            return {item[0] for item in cycles_prefs.get_device_types(bpy.context)}
        items = cycles_prefs.bl_rna.properties["compute_device_type"].enum_items
        return {str(item.identifier) for item in items}
    except Exception:
        return set()


def reset_for_tests() -> None:
    """Forget the once-per-session latch (tests only)."""
    global _startup_done, _hip_kernels
    _startup_done = False
    _hip_kernels = None
    _discovered_devices.clear()
