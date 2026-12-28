# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Extract the Outliner hierarchy (parenting) into plain dicts.

This is the structural backbone of the scene graph: every object is a node and
the only relationships are parent/child. The spatial layer is added on top of
these same nodes later.
"""


def collection_map(scene):
    """First child collection in this scene's Outliner order, even for shared objects."""
    mapping = {}
    stack = list(scene.collection.children)
    stack.reverse()
    seen = set()
    while stack:
        coll = stack.pop()
        key = coll.as_pointer()
        if key in seen:
            continue  # Collections can be linked under more than one parent.
        seen.add(key)
        name = coll.name
        for obj in coll.objects:
            mapping.setdefault(obj.name, name)
        stack.extend(reversed(list(coll.children)))
    return mapping


def _roots(parent):
    """Resolve each parent edge once, including chains deeper than Python's stack."""
    roots = {}
    for name in parent:
        if name in roots:
            continue
        if parent[name] is None:
            roots[name] = name
            continue
        path = set()
        cur = name
        while cur not in roots:
            next_name = parent[cur]
            if next_name is None:
                break
            if cur in path:
                # A malformed cycle has no root. Break it in the snapshot only,
                # so traversal in either direction also terminates.
                parent[cur] = None
                break
            path.add(cur)
            cur = next_name
        root = roots.get(cur, cur)
        roots[cur] = root
        for child in path:
            roots[child] = root
    return roots


def build_hierarchy(scene):
    """Return (parent, meta).

    parent : child name -> parent name (or None for top-level)
    meta   : name -> {"type", "coll", "root"}  (root = top-level ancestor name)
    """
    objs = list(scene.objects)
    names = {o.name for o in objs}

    parent = {}
    for obj in objs:
        p = obj.parent
        parent[obj.name] = p.name if (p is not None and p.name in names) else None

    roots = _roots(parent)
    coll = collection_map(scene)
    meta = {
        obj.name: {
            "type": obj.type,
            "coll": coll.get(obj.name, ""),
            "root": roots[obj.name],
        }
        for obj in objs
    }
    return parent, meta
