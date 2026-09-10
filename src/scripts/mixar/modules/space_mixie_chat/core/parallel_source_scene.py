# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Main-only resolution after file replacement; no factory RNA survives loading."""
from pathlib import Path


def load_and_bind(blend_file, prepared):
    import bpy
    if blend_file is not None:
        if type(blend_file) is not str or not Path(blend_file).is_absolute():
            raise ValueError('blend_file must be an absolute path')
        source = Path(blend_file).resolve(strict=True)
        if not source.is_file():
            raise ValueError('blend_file must identify a file')
        status = bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
        if status != {'FINISHED'}:
            raise RuntimeError('Could not load the requested scene')
    else:
        # This is the isolated factory scene, never a user-opened GUI session.
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
    return bind_current(prepared)


def bind_current(prepared):
    """Resolve declared inputs in the open scene without loading or deleting."""
    import bpy
    scene = bpy.context.scene
    for record in prepared:
        bindings, roots = {}, []
        seen = set()
        for alias, name in record['object_names'].items():
            obj = scene.objects.get(name)
            if obj is None:
                raise ValueError(f'{record["filename"]}: scene Object {name!r} does not exist')
            if obj in seen:
                raise ValueError(f'{record["filename"]}: an Object is declared more than once')
            seen.add(obj)
            if obj.type != 'MESH' or obj.data is None:
                raise ValueError(f'{name!r}: declared Object must own a Mesh')
            mesh = obj.data
            if (obj.library or mesh.library or obj.override_library or mesh.override_library or
                    not obj.is_editable or not mesh.is_editable):
                raise ValueError(f'{name!r}: linked or override data is not admitted')
            if obj.mode != 'OBJECT' or mesh.is_editmode or mesh.shape_keys is not None:
                raise ValueError(f'{name!r}: edit-mode or shape-key data is not admitted')
            bindings[alias] = obj
            roots.append((obj, mesh, mesh.vertices))
        record['bindings'] = bindings
        record['roots'] = tuple(roots)
        record['active_object'] = bindings.get(record['active_alias'])
        record['selection'] = tuple(bindings.values())
    return scene
