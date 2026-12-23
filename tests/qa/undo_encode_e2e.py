#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Linux QA, isolated disposable app only. Never save the edited test document."""

import json
import os
from pathlib import Path
import random
import sys

CREATE = """
s = drv.main_window().scene
for i in range(count):
    mesh = bpy.data.meshes.new('PushMesh%06d' % i)
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    obj = bpy.data.objects.new('PushObject%06d' % i, mesh)
    s.collection.objects.link(obj)
# Include the second-use write_shared path, node trees, packed data and
# non-trivial object callbacks. Leave long runs of independent meshes too.
clone = bpy.data.objects.new('SharedCopy', mesh.copy())
s.collection.objects.link(clone)
clone.modifiers.new('Bevel', 'BEVEL')
clone.constraints.new('LIMIT_LOCATION')
mat = bpy.data.materials.new('EncodeMaterial')
assert mat.node_tree is not None
clone.data.materials.append(mat)
image = bpy.data.images.new('EncodeImage', width=8, height=8)
image.pixels[0] = 0.25
image.pack()
assert image.packed_file is not None
bpy.data.texts.new('EncodeText').write('Initial')
result = True
"""

INVENTORY = """
# Enumerate every BlendData ID collection present in this particular file.
groups = {}
for prop in bpy.data.bl_rna.properties:
    if prop.type != 'COLLECTION':
        continue
    ids = getattr(bpy.data, prop.identifier)
    if not len(ids) or not isinstance(ids[0], bpy.types.ID):
        continue
    groups[prop.identifier] = len(ids)
result = groups
"""

STEP = """
import json, os, random, tempfile, time
rng = random.Random(seed)
w = drv.main_window()
wm = bpy.context.window_manager
assert wm.mixar_per_tab_undo or bpy.app.background
s = w.scene
changed = action
if action == 'rename':
    ids = getattr(bpy.data, group)
    # Sample a local editable ID. Avoid renaming a UI or library owner,
    # which can invalidate a running test's named context.
    candidates = [i for i in ids if i.is_editable and not i.library and not i.override_library
                  and not i.is_runtime_data]
    if not candidates:
        changed = 'read-only'
    else:
        item = rng.choice(candidates)
        if group in {'libraries', 'window_managers', 'workspaces', 'screens', 'brushes'} or (
                item.is_property_readonly('name')):
            item['qa_encode_%08x' % seed] = rng.random()
        else:
            item.name = 'QA_%08x_' % seed + item.name[:32]
        changed = group
elif action != 'baseline':
    objects = [o for o in w.view_layer.objects if o.type == 'MESH' and not o.library
               and not o.override_library and o.data and not o.data.library
               and not o.data.override_library and len(o.data.vertices)]
    obj = rng.choice(objects)
    if action == 'raw':
        obj['qa_large_array'] = list(range(40000))
    elif action == 'vertex':
        rng.choice(obj.data.vertices).co.x += 0.125
        obj.data.update()
    elif action == 'property':
        obj['encode_probe'] = [seed, seed+1, seed+2]
    elif action == 'copy':
        c = obj.copy()
        c.data = obj.data.copy()
        c['QA_temp'] = True
        s.collection.objects.link(c)
    elif action == 'remove':
        c = next(o for o in s.objects if o.as_pointer() == drv._encode_temp)
        bpy.data.objects.remove(c, do_unlink=True)
        del drv._encode_temp
    elif action == 'select':
        obj.select_set(not obj.select_get(view_layer=w.view_layer), view_layer=w.view_layer)
    else:
        obj.location[rng.randrange(3)] += rng.choice([-0.25, 0.25])
    if action == 'copy':
        drv._encode_temp = c.as_pointer()
w.view_layer.update()
keys = ['MIXAR_UNDO_VERIFY', 'MIXAR_UNDO_SERIAL', 'MIXAR_UNDO_PROFILE']
before = {k: os.environ.get(k) for k in keys}
try:
    os.environ.update(dict(zip(keys, ['1' if mode == 'verify' else '0',
                                       '1' if mode == 'serial' else '0', '1'])))
    # A native diagnostic is synchronous. Redirect only during this push,
    # without a pipe that can fill and block the app's event thread.
    with tempfile.TemporaryFile() as log:
        fd = os.dup(2)
        try:
            os.dup2(log.fileno(), 2)
            t = time.perf_counter()
            if bpy.app.background and action == 'baseline':
                # The ed operator initializes the headless undo stack.
                ok = 'FINISHED' in bpy.ops.ed.undo_push(message='Encode baseline')
            else:
                ok = wm.mixar_undo_push('Encode %d' % seed, scene=s)
            elapsed = (time.perf_counter() - t)*1000
        finally:
            os.dup2(fd, 2)
            os.close(fd)
        log.seek(0)
        records = []
        for line in log.read().decode(errors='replace').splitlines():
            if 'MIXAR_UNDO_ENCODE ' in line:
                records.append(dict(token.split('=',1) for token in
                                    line.split('MIXAR_UNDO_ENCODE ')[1].split()))
        latest = json.loads(wm.mixar_undo_history)['steps'][0]
        result = dict(mode=mode, action=changed, group=group, seed=seed, pushed=ok,
                      push_ms=elapsed, records=records, owner_map_ms=latest['owner_map_ms'],
                      owner_reused=latest['owner_reused'], per_tab=wm.mixar_per_tab_undo)
        if mode != 'verify':
            result['outside_writer_ms'] = elapsed - sum(float(r['total_ms']) for r in records)
finally:
    for k, value in before.items():
        if value is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = value
"""


class Background:
    """Use the same push sequence in bare Mixar without the GUI harness."""

    def main_window(self):
        return bpy.data.window_managers[0].windows[0]

    def eval(self, script):
        namespace = dict(bpy=bpy, drv=self)
        window = self.main_window()
        with bpy.context.temp_override(window=window, screen=window.screen):
            exec(script, namespace)
        return namespace["result"]


def run(qa):
    background = isinstance(qa, Background)
    out = Path(os.environ.get("QA_SCENARIO_OUT", "qa-out/undo-encode"))
    out.mkdir(parents=True, exist_ok=True)
    seed = int(os.environ.get("QA_UNDO_SEED", "4530"))
    rng = random.Random(seed)
    if not background:
        reset(qa)
    path = os.environ.get("QA_UNDO_INPUT")
    if path:
        if background:
            opened = bpy.ops.wm.open_mainfile(filepath=path)
        else:
            opened = qa.eval(f"result = list(bpy.ops.wm.open_mainfile(filepath={path!r}))")
            qa.cmd("wait_login", timeout=45)
        if 'FINISHED' not in opened:
            raise RuntimeError(f"Cannot open {path}")
    else:
        count = int(os.environ.get("QA_UNDO_STATIC_OBJECTS", "4096"))
        qa.eval(f"count={count}\n" + CREATE)
    if not background:
        qa.cmd("dismiss_chat")
    groups = qa.eval(INVENTORY)
    rows = [dict(seed=seed, inventory=groups)]

    def push(action, group="", mode="verify", key=None):
        key = key or rng.randrange(1, 1 << 28)
        row = qa.eval(f"action={action!r}\ngroup={group!r}\nmode={mode!r}\nseed={key}\n" + STEP)
        rows.append(row)
        (out / "details.json").write_text(json.dumps(rows, indent=2) + "\n")
        if not row["pushed"] or not row["records"]:
            raise AssertionError(row)
        for record in row["records"]:
            if record["result"] != ("ok" if mode == "verify" else "profile"):
                raise AssertionError(row)
            if mode == "serial" and any(int(record[k]) for k in ("objects", "meshes", "collections")):
                raise AssertionError(row)
        return row["records"][-1]

    push("baseline")
    names = sorted(groups)
    rng.shuffle(names)
    for name in names:
        push("rename", name)
        push(rng.choice(["move", "vertex", "select", "property"]))
    push("raw")
    push("copy")
    push("remove")
    for _ in range(int(os.environ.get("QA_UNDO_RANDOM_STEPS", "24"))):
        push(rng.choice(["move", "vertex", "select", "property"]))
    # Compare like-for-like changes from the same seed without the replay pass.
    profile_key = rng.randrange(1, 1 << 28)
    for mode in ("serial", "parallel", "parallel", "serial"):
        push("move", mode=mode, key=profile_key)
    for kind in ("objects", "meshes"):
        if groups.get(kind, 0) >= 2048 and not any(
                int(r[kind]) for row in rows[1:] if row["mode"] == "verify" for r in row["records"]):
            raise AssertionError(f"No worker coverage for {kind}")
    if max(groups.get("objects", 0), groups.get("meshes", 0)) >= 2048 and not any(
            int(r["off_main"]) for row in rows[1:] if row["mode"] == "verify" for r in row["records"]):
        raise AssertionError("No published IDs actually ran off the main thread")
    return {"pushes": len(rows)-1, "seed": seed, "backend_turns": 0}


if __name__ == "__main__":
    if "bpy" in sys.modules:
        import bpy
        if not bpy.app.background:
            raise RuntimeError("Run inside an isolated background process or use QA_HARNESS")
        print(json.dumps(run(Background())))
    else:
        sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
        sys.path.insert(0, str(Path(__file__).parent))
        from lib import run_scenario
        from undo_turn_fixture import reset
        run_scenario("undo_encode_e2e", run)
