# SPDX-FileCopyrightText: 2024 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Auth, URL, and cache-directory helpers for the material registry.

Kept separate from material_registry.py to stay under the 500-line limit and
to allow testing auth/URL logic independently of Blender's bpy module.
"""
import os
import tempfile
from functools import partial

from mixar.modules.common.api.core.worker_pool import HTTPWorkerPool
from ....config.logging_config import get_logger

logger = get_logger(__name__)
_scripts = None


def _get_auth_token() -> str:
    try:
        from ...auth.core.auth import get_access_token
        return get_access_token() or ""
    except Exception:
        return ""


def _get_base_url() -> str:
    try:
        from ....config.config import get_server_url
        return get_server_url() or ""
    except Exception:
        return ""


def _get_cache_dir() -> str:
    """Resolve the script cache on the main thread. Writers create it on demand."""
    try:
        import bpy
        cache_dir = bpy.utils.user_resource('DATAFILES', path='mixar/material_cache')
    except Exception:
        cache_dir = os.path.join(os.path.expanduser("~"), ".mixar", "material_cache")
    return cache_dir


def write_cache(path, data):
    """Publish a complete script or thumbnail, including on concurrent first use."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=folder)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def _read_script(material_id, local_path, cache_file):
    """Only plain strings cross into the worker. Node creation stays in the operator."""
    from . import material_registry as registry

    for path in (local_path, cache_file):
        if path:
            try:
                with open(path, encoding="utf-8") as handle:
                    script = handle.read()
                if script:
                    return script
            except (OSError, UnicodeError):
                continue

    token = registry._get_auth_token()
    base_url = registry._get_base_url()
    if not token or not base_url:
        return None
    from .matgen_client import fetch_script_blocking

    script = fetch_script_blocking(material_id, token, base_url)
    if script:
        try:
            write_cache(cache_file, script.encode("utf-8"))
        except OSError as exc:
            logger.warning("Could not cache script for %s: %s", material_id, exc)
    return script


def script_reader(material):
    """Resolve Blender-owned paths on the main thread, before dispatching I/O."""
    from . import material_registry as registry

    key = material.material_id
    cache = os.path.join(registry._get_cache_dir(), f"{key}.py")
    return partial(_read_script, key, material.script_path, cache)


def start_script_load(material):
    """A small, separate queue keeps user clicks ahead of thumbnail backlogs."""
    global _scripts
    if _scripts is None:
        _scripts = HTTPWorkerPool(2, name="MixarMaterial")
    return _scripts.submit(script_reader(material))


def stop_script_loads():
    global _scripts
    if _scripts is not None:
        _scripts.shutdown(wait=False, cancel_futures=True)
        _scripts = None
