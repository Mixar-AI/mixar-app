# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""A value-only baseline plus a sparse overlay of local transform edits.

Do not keep RNA, depsgraph iterators, or even original ID addresses across callbacks.
The graph can omit deleted IDs, unlinked users, and changes to other view layers.
Reconcile membership, shared geometry, material users and ambiguous waves together.
"""
from types import BuiltinFunctionType

from . import scene_diff

_MAX_WAVE = 128


def _rounded(vector):
    return tuple(round(float(v), 5) for v in vector)


def _decode(row, details):
    uid, kind, slots, loc, rot, scale, counts, detailed = row
    if detailed:
        sig = details[uid]
        return dict(sig, type=kind) if sig is not None else None
    mesh = dict(zip(("vertices", "edges", "faces"), counts)) if kind == 1 else {}  # OB_MESH
    return {"type": kind, "materials": slots, "loc": _rounded(loc), "rot": _rounded(rot),
            "scale": _rounded(scale), "mesh": mesh, "modifiers": []}


class Baseline:
    def __init__(self, scene, snapshot):
        self.snapshot = snapshot
        self.token, owners = snapshot("history", scene.session_uid)
        schemas = {}
        self.details = {obj.session_uid: scene_diff._obj_sig(obj, schemas) for obj in owners}
        self.overlay = {}
        self.pending = {}
        self.broad = False
        self.frame = getattr(scene, "frame_current_final", None)

    def note(self, scene, graph):
        """Return whether to arm the quiet timer. A broad invalidation is sticky."""
        if self.frame != getattr(scene, "frame_current_final", None) or any(
                graph.id_type_updated(t) for t in ("MATERIAL", "NODETREE", "COLLECTION", "WORLD")):
            self.broad = True
            return True
        # Mark broad *before* inspecting a transient iterator. An exception, overflow
        # or unclassified ID must not leave an apparently complete partial update.
        previously_broad = self.broad
        self.broad = True
        seen = False
        changed = False
        schemas = {}
        for index, update in enumerate(graph.updates):
            if index >= _MAX_WAVE:
                return True
            evaluated = update.id
            if self.snapshot("selection", 0, None, evaluated):
                seen = True
                continue
            if previously_broad:
                return True
            obj = evaluated.original
            kind = obj.bl_rna.identifier
            # A non-selection Scene can be the only evidence of a missing ID.
            # Keep it broad even if a different object moved in this wave.
            if kind != "Object" or update.is_updated_geometry or update.is_updated_shading:
                return True
            name = obj.name
            row = self.snapshot("row", 0, self.token, name)
            if not row or row[0] != obj.session_uid or obj.mode == 'EDIT':
                return True
            if row[2] != len(obj.material_slots):
                return True
            seen = True
            if not update.is_updated_transform:
                return True
            if row[-1] or obj.modifiers:
                sig = scene_diff._obj_sig(obj, schemas)
                if sig is None:
                    return True
                self.pending[name] = dict(sig, type=row[1])
            else:
                self.pending[name] = dict(_decode(row, self.details), loc=_rounded(obj.location),
                                          rot=_rounded(obj.rotation_euler), scale=_rounded(obj.scale))
            changed = True
            if len(self.pending) > _MAX_WAVE:
                return True
        # Preserve an earlier invalidation without pushing its deadline out for a click.
        self.broad = previously_broad or not seen
        return changed or not seen

    def drain(self, scene, *, compare=True):
        if self.broad or not self.pending or self.frame != getattr(scene, "frame_current_final", None):
            after = Baseline(scene, self.snapshot)
            if not compare:
                return after, None
            return after, scene_diff.diff_snapshots(self._side(after), after._side(self, self.overlay))

        before, after = {}, {}
        for name, current in self.pending.items():
            base = _decode(self.snapshot("row", 0, self.token, name), self.details)
            if compare:
                before[name] = self.overlay.get(name, base)
                after[name] = current
            if current == base:
                self.overlay.pop(name, None)
            else:
                self.overlay[name] = current
        self.pending.clear()
        if not compare:
            return self, None
        return self, scene_diff.diff_snapshots({"objects": before}, {"objects": after})

    def _side(self, other, forced=()):
        rows = self.snapshot("diff", 0, self.token, other.token)
        # An edit can return to the native baseline after a sparse move. Its row
        # then compares equal natively and still needs to be present on both sides.
        for name in forced:
            if name not in rows:
                row = self.snapshot("row", 0, self.token, name)
                if row is not None:
                    rows[name] = row
        objects = {name: _decode(row, self.details) for name, row in rows.items()}
        objects.update(self.overlay)
        return {"objects": objects, "materials": self.snapshot("materials", 0, self.token)}


def prime(scene, app):
    native = getattr(getattr(app, "timers", None), "_mixar_snapshot", None)
    if isinstance(native, BuiltinFunctionType):
        return Baseline(scene, native)
    return scene_diff.snapshot_scene(scene)


def capture(scene, app, before, *, compare=True):
    if isinstance(before, Baseline):
        return before.drain(scene, compare=compare)
    after = prime(scene, app)
    if not compare or before is None or isinstance(after, Baseline):
        return after, None
    return after, scene_diff.diff_snapshots(before, after)
