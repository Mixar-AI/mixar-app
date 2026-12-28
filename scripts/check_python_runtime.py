# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fail the build on a mixed NumPy install or broken bundled dependencies."""

import importlib.util
from pathlib import Path
import sys

# Blender's build_files/build_environment/cmake/versions.cmake, never a pip requirement.
BLENDER_NUMPY_VERSION = "2.3.4"


def check_numpy():
    # CMake copies over an existing tree. Even if version.py is restored, a
    # previous pip --target install can leave other binaries and metadata behind.
    error = (f"Expected only Blender's NumPy {BLENDER_NUMPY_VERSION}. "
             "Close Mixar and run make clean_build to restore Blender's files.")
    spec = importlib.util.find_spec("numpy")
    if not spec or not spec.origin:
        raise SystemExit(error)
    site = Path(spec.origin).resolve().parent.parent
    metadata = {p.name for p in site.glob("numpy-*.dist-info")}
    expected = f"numpy-{BLENDER_NUMPY_VERSION}.dist-info"
    if metadata != {expected} or not site.is_relative_to(Path(sys.prefix).resolve()):
        raise SystemExit(f"{error} Found {sorted(metadata)} in {site}")
    # Even a same-version PyPI wheel installed with --target leaves private
    # libraries or console scripts here that Blender's copy doesn't ship.
    for extra in ("numpy.libs", "bin/numpy-config", "Scripts/numpy-config.exe"):
        if (site / extra).exists():
            raise SystemExit(f"{error} Found {site / extra}")
    try:
        import numpy
    except (ImportError, OSError) as exc:
        raise SystemExit(f"{error} {exc}") from exc
    if numpy.__version__ != BLENDER_NUMPY_VERSION:
        raise SystemExit(f"{error} Imported {numpy.__version__}")


if __name__ == "__main__":
    check_numpy()

    import pypdfium2
    import truststore
    from cryptography.hazmat.bindings import _rust
    import h5py
    from jsonschema import Draft202012Validator
    from mcp import ClientSession
    from mcp.server import Server
    from mcp.server.stdio import stdio_server

    assert all((truststore, _rust, h5py, Draft202012Validator, ClientSession, Server, stdio_server))
    pins = Path(__file__).with_name("python_requirements_no_deps.txt").read_text(encoding="utf-8")
    if f"h5py=={h5py.__version__}" not in pins.splitlines():
        raise SystemExit(f"Unexpected bundled h5py version {h5py.__version__}")
    # PDFium loads its own shared library: the import proves the wheel matched this
    # platform (the app only advertises PDF support when it imports).
    assert pypdfium2.PdfDocument
    print("Bundled trust, MCP, PDF and native runtime imports passed")
