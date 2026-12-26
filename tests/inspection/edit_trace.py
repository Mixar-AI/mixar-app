# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Record the user-visible effects of the same edits across fresh processes."""
import json
from pathlib import Path
import threading


class EditTrace:
    def __init__(self, displayed, agent, native, idle):
        self.layers = displayed, agent
        self.native = native
        self.idle = idle
        self.main = threading.get_ident()
        self.stage = 'before edits'
        self.passes = []
        self.additions = set()
        self.observed = {}
        self.errors = []

    def post(self, scene, graph):
        # Handler exceptions do not propagate through ViewLayer.update().
        try:
            assert threading.get_ident() == self.main
            layer = graph.view_layer.name
            rows = []
            for update in graph.updates:
                original = update.id.original
                if original.session_uid in self.additions:
                    self.observed.setdefault(layer, set()).add(original.session_uid)
                # Session UIDs vary between runs. All fixture IDs are local,
                # with unique names per type, including the two duplicates.
                rows.append((original.bl_rna.identifier, original.name_full,
                             update.is_updated_transform, update.is_updated_geometry,
                             update.is_updated_shading))
            if rows:
                self.passes.append((self.stage, scene.name, layer, sorted(rows)))
        except Exception as exc:
            self.errors.append(repr(exc))

    def link(self, blocker, collection, linked):
        self.stage = 'link ' + collection.name
        try:
            extra = blocker.copy()
            extra.location.z = 6
            self.additions.add(extra.session_uid)
            collection.objects.link(extra)
            assert all(self.native('changed', 0, vl.depsgraph) for vl in self.layers)
        finally:
            # Let the engine enter frame evaluation while the layers are
            # dirty. Flushing first would serialize away the resync race.
            linked.set()
        for vl in self.layers[:1 if self.idle else 2]:
            vl.update()
            assert self.observed.get(vl.name) == self.additions, (self.stage, vl.name, self.errors)
            assert not self.native('changed', 0, vl.depsgraph)
        self.stage = 'between updates'

    def finish(self):
        assert not self.errors, self.errors
        assert len(self.additions) == 2
        assert self.observed == {vl.name: self.additions for vl in self.layers}, self.observed
        assert all(not self.native('changed', 0, vl.depsgraph) for vl in self.layers)
        Path('edit.json').write_text(json.dumps(self.passes), encoding='utf8')
