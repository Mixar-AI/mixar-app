# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Metadata-only discovery. Run inside a private headless Mixar process."""

import json
from os.path import normcase
import sys
from pathlib import Path


def discover(roots, load):
    items = []
    failures = []
    for library, directory in roots:
        root = Path(directory)
        # Don't translate a disconnected volume into a server-side removal.
        if not directory or not root.is_dir():
            failures.append((library, "Missing library folder"))
            continue
        for folder, _, files in root.walk(on_error=_raise):
            for filename in files:
                # Match the previous glob's Windows case rules without changing asset identities.
                if not normcase(filename).endswith(".blend"):
                    continue
                path = folder / filename
                rel = str(path.relative_to(root))
                try:
                    with load(str(path), assets_only=True) as (data, _):
                        groups = (("OBJECT", list(data.objects)),
                                  ("COLLECTION", list(data.collections)))
                except Exception as exc:
                    failures.append((f"{library}/{rel}", str(exc)))
                    continue
                for kind, names in groups:
                    for name in names:
                        items.append(dict(kind=kind, name=name, library=library,
                                          blend_str=str(path), rel_path=rel))
    return items, failures


def _raise(error):
    raise error


if __name__ == "__main__":
    import bpy

    work = Path(sys.argv[-1])
    roots = json.loads((work / "roots.json").read_text(encoding="utf8"))
    result = discover(roots, bpy.data.libraries.load)
    (work / "result.json").write_text(json.dumps(result), encoding="utf8")
