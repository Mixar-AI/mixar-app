# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Free script objects whose add-on type is already gone (mixar-backend#2338).

    python3 tests/qa/freed_rna_type_quit_e2e.py --binary /path/to/mixar --out /tmp/freed-type

An add-on's render engine keeps `self.report`: a bound function that holds the engine's type and no
owner ID. Unregistering the add-on frees the type, and the function is freed after that:

- `quit`: by Python's shutdown, after quitting disabled the add-on. The production crash:
  WM_exit > Py_Finalize > pyrna_func_dealloc > BPy_rna_node_liveness_untrack > RNA_struct_is_a.
- `running`: by `del`, in a session that goes on.

Each case runs in its own background process, twice: plain, and with the type's memory reused. A freed
type's old bytes often survive for a while, so without the fix a plain run can pass by luck. For the
second kind the add-on allocates blocks from the app's own allocator right after unregistering and
fills them, as any other code may do. No GUI, sign-in, network or generation requests.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

CASES = ("quit", "running")
ADDON = "mixar_qa_freed_type"
ADDON_SOURCE = '''
import builtins
import ctypes
import os
import sys
import bpy

bl_info = {"name": "Freed type", "blender": (4, 0, 0), "category": "Development"}


class MixarQAFreedTypeEngine(bpy.types.RenderEngine):
    bl_idname = "MIXAR_QA_FREED_TYPE"
    bl_label = "Freed Type"

    def render(self, depsgraph):
        builtins._mixar_qa_held.append(self.report)


def register():
    bpy.utils.register_class(MixarQAFreedTypeEngine)


def unregister():
    address = MixarQAFreedTypeEngine.bl_rna.as_pointer()
    bpy.utils.unregister_class(MixarQAFreedTypeEngine)
    reused = bool(os.environ.get("MIXAR_QA_REUSE_FREED_MEMORY")) and reuse_freed_memory(address)
    print("QA: type freed, functions held:", len(builtins._mixar_qa_held), "memory reused:", reused, flush=True)


def reuse_freed_memory(address):
    """Take and fill blocks of every size a type can have; True when one of them is the type's."""
    libc = ctypes.CDLL("ucrtbase" if sys.platform == "win32" else None)
    libc.malloc.restype, libc.malloc.argtypes = ctypes.c_void_p, [ctypes.c_size_t]
    found = False
    for size in range(128, 2049, 16):
        for _ in range(8):   # never given back, so each call returns another block
            block = libc.malloc(size)
            ctypes.memset(block, 0xAB, size)
            found |= block == address
    return found
'''


def child(case):
    """Inside Mixar."""
    import builtins
    import gc

    import addon_utils
    import bpy

    builtins._mixar_qa_held = held = []
    # A live node wrapper: with nothing tracked at all, cleanup has no work to do.
    material = bpy.data.materials.new("QA")
    material.use_nodes = True
    builtins._mixar_qa_nodes = list(material.node_tree.nodes)
    assert addon_utils.enable(ADDON) is not None
    render = bpy.context.scene.render
    engine, render.engine = render.engine, "MIXAR_QA_FREED_TYPE"
    render.resolution_x = render.resolution_y = 8
    assert bpy.ops.render.render() == {"FINISHED"}
    render.engine = engine
    assert held and all(type(function).__name__ == "bpy_func" for function in held)
    if case == "running":
        addon_utils.disable(ADDON)
        held.clear()
        gc.collect()
        assert builtins._mixar_qa_nodes[0].name
    print("QA: script finished", case, flush=True)


def run(binary, out, case, reuse):
    name = case + ("-memory-reused" if reuse else "")
    log = out / (name + ".log")
    command = [binary, "--background", "--factory-startup", "--python-exit-code", "3",
               "--python", str(Path(__file__).resolve()), "--", "--child", case]
    env = {**os.environ, "MIXAR_USER_RESOURCES": str(out / name),
           "MIXAR_QA_FREED_TYPE_DIR": str(out), "MIXAR_QA_REUSE_FREED_MEMORY": "1" if reuse else ""}
    with log.open("w") as output:
        try:
            code = subprocess.run(command, env=env, stdout=output, stderr=subprocess.STDOUT, timeout=90).returncode
        except subprocess.TimeoutExpired:
            code = "timeout"
    text = log.read_text(errors="replace")
    result = {"case": name, "exit": code, "type_freed": "QA: type freed, functions held: 1 " in text,
              "memory_reused": "memory reused: True" in text, "script_finished": "QA: script finished" in text}
    if isinstance(code, int) and code < 0:
        result["signal"] = signal.Signals(-code).name
    # A run that never freed the type, or never got its memory back, proves nothing.
    result["ok"] = (code == 0 and result["type_freed"] and result["script_finished"]
                    and result["memory_reused"] == reuse)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--out", default="/tmp/mixar-freed-type")
    args = parser.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    (out / (ADDON + ".py")).write_text(ADDON_SOURCE)
    results = [run(args.binary, out, case, reuse) for reuse in (False, True) for case in CASES]
    for result in results:
        print(json.dumps(result), flush=True)
    (out / "verdict.json").write_text(json.dumps(results, indent=2) + "\n")
    return 0 if all(result["ok"] for result in results) else 1


if __name__ == "__main__":
    if "--child" in sys.argv:
        sys.path.insert(0, os.environ["MIXAR_QA_FREED_TYPE_DIR"])
        child(sys.argv[sys.argv.index("--child") + 1])
    else:
        sys.exit(main())
