# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Census the handles of isolated offline Mixar processes during file reads.

Use the Windows QA runner environment or pass --mixar path/to/mixar.exe.
"""
import argparse
from collections import Counter, defaultdict
import ctypes as c
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import traceback

WARMUP, OPENS = 8, 24
VARIANTS = ("normal", "without_bubble", "without_handlers", "background",
            "opengl", "extra_window", "minimise_chat")
# Module prefix of the load callbacks a variant removes.
REMOVED = {"without_bubble": ("mixar.bootstrap.agent_bubble", "mixar.modules.agent_bubble"),
           "without_handlers": ("mixar",)}
TIMEOUT = 75
PROCESS_HANDLE_INFORMATION = 51
OBJECT_NAME_INFORMATION, OBJECT_TYPE_INFORMATION = 1, 2
# Naming these never blocks, unlike a pipe or a device.
NAMED = ("Mutant", "Section", "Event", "Semaphore")
FILE_TYPE_DISK = 1
FILE_NAME_OPENED = 8
DUPLICATE_SAME_ACCESS = 2
WAIT_TIMEOUT = 258
HANDLE, ULONG = c.c_void_p, c.c_uint32
CURRENT = HANDLE(-1)


class Entry(c.Structure):
    """PROCESS_HANDLE_TABLE_ENTRY_INFO, following two ULONG_PTR header fields."""
    _fields_ = [("handle", HANDLE), ("handles", c.c_size_t), ("pointers", c.c_size_t),
                ("access", ULONG), ("index", ULONG), ("attributes", ULONG), ("reserved", ULONG)]


class UnicodeString(c.Structure):
    _fields_ = [("length", c.c_uint16), ("capacity", c.c_uint16), ("buffer", HANDLE)]


def query(fn, handle, kind, size):
    needed = ULONG()
    while size <= 64 << 20:
        buffer = c.create_string_buffer(size)
        status = fn(handle, kind, buffer, size, c.byref(needed)) & 0xffffffff
        if status == 0:
            return buffer
        if status not in (0xc0000004, 0xc0000023, 0x80000005):
            raise OSError(f"{fn.__name__} NTSTATUS {status:#x}")
        size = max(2 * size, needed.value)
    raise RuntimeError("handle query exceeded buffer limit")


def entries(buffer):
    offset = 2 * c.sizeof(c.c_size_t)
    count = c.c_size_t.from_buffer(buffer).value
    if not 0 < count <= (len(buffer) - offset) // c.sizeof(Entry):
        raise ValueError(f"invalid handle count {count}")
    return (Entry * count).from_buffer(buffer, offset)


class Census:
    def __init__(self):
        nt, kernel = c.WinDLL("ntdll"), c.WinDLL("kernel32", use_last_error=True)

        def bind(fn, result, *args):
            fn.restype, fn.argtypes = result, args
            return fn

        args = (HANDLE, ULONG, HANDLE, ULONG, c.POINTER(ULONG))
        self.snapshot = bind(nt.NtQueryInformationProcess, c.c_int32, *args)
        self.object_info = bind(nt.NtQueryObject, c.c_int32, *args)
        self.count = bind(kernel.GetProcessHandleCount, c.c_int, HANDLE, c.POINTER(ULONG))
        self.duplicate = bind(kernel.DuplicateHandle, c.c_int, HANDLE, HANDLE, HANDLE,
                              c.POINTER(HANDLE), ULONG, c.c_int, ULONG)
        self.close = bind(kernel.CloseHandle, c.c_int, HANDLE)
        self.wait = bind(kernel.WaitForSingleObject, ULONG, HANDLE, ULONG)
        self.exit_code = bind(kernel.GetExitCodeThread, c.c_int, HANDLE, c.POINTER(ULONG))
        self.thread_id = bind(kernel.GetThreadId, ULONG, HANDLE)
        self.file_type = bind(kernel.GetFileType, ULONG, HANDLE)
        self.path = bind(kernel.GetFinalPathNameByHandleW, ULONG, HANDLE, c.c_wchar_p, ULONG, ULONG)

    def total(self):
        value = ULONG()
        if not self.count(CURRENT, c.byref(value)):
            raise c.WinError(c.get_last_error())
        return value.value

    def type_name(self, handle):
        return self.string(handle, OBJECT_TYPE_INFORMATION)

    def string(self, handle, kind):
        try:
            data = query(self.object_info, handle, kind, 1024)
        except OSError:
            return None  # A worker may have closed the handle since the snapshot.
        name = UnicodeString.from_buffer(data)
        start = c.addressof(data)
        if kind == OBJECT_NAME_INFORMATION and not name.length:
            return ""
        if not name.buffer or not start <= name.buffer <= start + len(data) - name.length:
            raise ValueError("invalid object string")
        return c.wstring_at(name.buffer, name.length // 2)

    def detail(self, handle, kind):
        if kind == "File" and self.file_type(handle) != FILE_TYPE_DISK:
            return "<non-disk or unavailable>"
        # Pin and recheck the object before querying a path or waiting. Slots can be reused.
        target = HANDLE()
        if not self.duplicate(CURRENT, handle, CURRENT, c.byref(target),
                              0, False, DUPLICATE_SAME_ACCESS):
            return None
        copy = target.value
        try:
            if self.type_name(copy) != kind:
                return None
            if kind == "Thread":
                state = {0: "exited", WAIT_TIMEOUT: "running"}.get(self.wait(copy, 0), "unknown")
                code = ULONG()
                if state == "unknown" and self.exit_code(copy, c.byref(code)):
                    state = "running" if code.value == 259 else "exited"  # STILL_ACTIVE
                return {"id": self.thread_id(copy), "state": state}
            if self.file_type(copy) == FILE_TYPE_DISK:
                buf = c.create_unicode_buffer(32768)
                if 0 < self.path(copy, buf, len(buf), FILE_NAME_OPENED) < len(buf):
                    return buf.value
            return None
        finally:
            if not self.close(copy):
                raise OSError("cannot close inspection handle")

    def sample(self, opened):
        rows = entries(query(self.snapshot, CURRENT, PROCESS_HANDLE_INFORMATION, 128 << 10))
        # A reused slot should not mislabel every handle of the same type.
        votes = defaultdict(Counter)
        for row in rows:
            name = self.type_name(row.handle)
            if name:
                votes[row.index][name] += 1
        names = {index: kinds.most_common(1)[0][0] for index, kinds in votes.items()}
        if not names:
            raise RuntimeError("no object types resolved")
        counts, files, objects, threads = Counter(), Counter(), Counter(), {}
        for row in rows:
            kind = names.get(row.index, f"Unknown[{row.index}]")
            counts[kind] += 1
            if kind == "File":
                files[self.detail(row.handle, kind) or "<unavailable>"] += 1
            elif kind == "Thread":
                threads[hex(row.handle)] = self.detail(row.handle, kind) or {"state": "unknown"}
            elif kind in NAMED:
                label = self.string(row.handle, OBJECT_NAME_INFORMATION) or "<unnamed>"
                objects[f"{kind} access={row.access:#x} {label}"] += 1
        return dict(opened=opened, total=len(rows), counts=counts, files=files, threads=threads,
                    objects=objects)


def mixar_handlers(handlers, remove=()):
    found = []
    for event in ("load_pre", "load_post"):
        callbacks = getattr(handlers, event)
        for callback in tuple(callbacks):
            module = getattr(callback, "__module__", "") or ""
            if module.partition(".")[0] == "mixar":
                name = getattr(callback, "__qualname__", type(callback).__qualname__)
                found.append(f"{event} {module}.{name}")
                if any(module == p or module.startswith((p + ".", p + "_")) for p in remove):
                    callbacks.remove(callback)
    return found


def extra_window(bpy, _scene):
    """Open and close a plain second window, without reading a file."""
    wm = bpy.context.window_manager
    before = {w.as_pointer() for w in wm.windows}
    if "FINISHED" not in bpy.ops.wm.window_new():
        raise RuntimeError("no second window")
    yield .25
    window, = [w for w in wm.windows if w.as_pointer() not in before]
    with bpy.context.temp_override(window=window):
        bpy.ops.wm.window_close()
    yield .25


def minimise_chat(bpy, _scene):
    """Minimise the chat and bring it back, without reading a file."""
    for _ in range(2):
        with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
            if "FINISHED" not in bpy.ops.mixar.bubble_toggle_minimise():
                raise RuntimeError("chat did not toggle")
        yield .25


WINDOW_ONLY = {"extra_window": extra_window, "minimise_chat": minimise_chat}


def sequence(bpy, variant, scene, result):
    background = variant == "background"
    if bpy.app.background != background or getattr(sys, "large_scene_mode", None) != "mixar":
        raise RuntimeError("wrong app mode or missing offline profile")
    if not background:
        import bootstrap
        import bench_driver
        bench_driver.check_mode("mixar")
        while not bootstrap._ui_loading_complete:
            yield .05
        if not sys.modules["mixar.modules.space_mixie_chat.ui.operators.auth_ops"].benchmark_offline:
            raise RuntimeError("offline login stub missing")
        yield .4
    remove = REMOVED.get(variant, ())
    handlers = mixar_handlers(bpy.app.handlers, remove)
    if not background and not handlers:
        raise RuntimeError("Mixar load handlers missing")
    census = Census()
    totals = [census.total()]
    samples = [census.sample(0)]
    for opened in range(1, OPENS + 1):
        if variant in WINDOW_ONLY:
            yield from WINDOW_ONLY[variant](bpy, scene)
            totals.append(census.total())
            if opened in (WARMUP, OPENS):
                samples.append(census.sample(opened))
            continue
        if remove:
            mixar_handlers(bpy.app.handlers, remove)
        if opened > 1:
            bpy.data.objects["Bench000000"].location.x += 1
        if background:
            status = bpy.ops.wm.open_mainfile(filepath=str(scene), load_ui=False, use_scripts=False)
            if "FINISHED" not in status:
                raise RuntimeError(f"open failed: {status}")
        else:
            bench_driver.open_file(scene, full=True)
            yield .5
        x = bpy.data.objects["Bench000000"].location.x
        if opened == 1:
            original = x
        if x != original or Path(bpy.data.filepath).resolve() != scene:
            raise RuntimeError(f"fixture not restored on open {opened}")
        totals.append(census.total())
        if opened in (WARMUP, OPENS):
            samples.append(census.sample(opened))
    result.write_text(json.dumps(dict(variant=variant, pid=os.getpid(), handlers=handlers,
                                      totals=totals, samples=samples), indent=2), encoding="utf-8")


def child(variant, scene, result):
    import bpy
    sys.path.insert(0, str(Path(__file__).resolve().parent / "large_scene"))
    steps = sequence(bpy, variant, Path(scene), Path(result))
    if bpy.app.background:
        for _ in steps:
            pass
        return
    bpy.app.use_userpref_skip_save_on_exit = True
    prefs = bpy.context.preferences
    prefs.view.show_splash = prefs.view.use_save_prompt = False
    prefs.filepaths.use_auto_save_temporary_files = False
    prefs.filepaths.temporary_directory = os.environ["TEMP"]

    def tick():
        if steps.gi_running:
            return .01
        try:
            delay = next(steps, None)
            if delay is not None:
                return delay
        except BaseException:
            traceback.print_exc()
        import bench_actions
        with bench_actions.context():
            bench_actions.done(bpy.ops.wm.quit_blender())
        return None

    bpy.app.timers.register(tick, first_interval=.1, persistent=True)


def report(data):
    samples = data["samples"]
    if len(data["totals"]) != OPENS + 1 or [s["opened"] for s in samples] != [0, WARMUP, OPENS]:
        raise ValueError("incomplete replay")
    if any(not s["total"] or sum(s["counts"].values()) != s["total"] for s in samples):
        raise ValueError("invalid census")
    print(f"\n{data['variant']} pid={data['pid']} Mixar load callbacks={len(data['handlers'])}")
    print("GetProcessHandleCount", *data["totals"])
    print(f"{'type':26} {'start':>7} {WARMUP:>7} {OPENS:>7}  delta  per open")

    def line(label, counts):
        first, warm, last = counts
        delta = last - warm
        rate = delta / (OPENS - WARMUP)
        print(f"{label:26} {first:7} {warm:7} {last:7} {delta:+6}  {rate:+.4f}")
        return rate

    for kind in sorted(set().union(*(s["counts"] for s in samples))):
        line(kind, [s["counts"].get(kind, 0) for s in samples])
    for state in ("exited", "running", "unknown"):
        line("  Thread " + state, [sum(t["state"] == state for t in s["threads"].values())
                                   for s in samples])
    rate = line("Total", [s["total"] for s in samples])
    for path, count in (Counter(samples[-1]["files"]) - Counter(samples[1]["files"])).most_common():
        print(f"  File +{count} {path}")
    grown = Counter(samples[-1].get("objects", {})) - Counter(samples[1].get("objects", {}))
    for label, count in grown.most_common(12):
        print(f"  +{count} {label}")
    return rate


def main(argv=None):
    if sys.platform != "win32":
        print("SKIP Windows process handle census")
        return 0
    from large_scene import run
    from windows_qa import binary, evidence

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mixar", type=run.executable)
    args = parser.parse_args(argv)
    deadline = time.monotonic() + len(VARIANTS) * TIMEOUT
    exe = args.mixar or binary()
    out = (evidence("open-handles") if os.getenv("QA_SCENARIO_OUT")
           else Path(tempfile.mkdtemp(prefix="open-handles-")))
    print("Results", out, flush=True)
    failed = False
    rates = {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        root = Path(tmp).resolve()
        fixture = run.options(["--mixar", exe, "--modes", "mixar", "--quick",
                               "--out", str(root / "fixture"), "--timeout", "20"])
        try:
            blend, _ = run.scene_file(fixture)
            scene = blend.rename(blend.with_suffix(".mixar"))
        except Exception as exc:
            log = fixture.out / "generate" / "app.log"
            if log.exists():
                shutil.copyfile(log, out / "generate.log")
            print("FAIL fixture", exc)
            return 1
        for variant in VARIANTS:
            work = root / variant
            result = out / (variant + ".json")
            flags = ["--background"] if variant == "background" else ["-p", "10", "10", "960", "640"]
            if variant == "opengl":
                flags += ["--gpu-backend", "opengl"]
            command = [exe, *flags, *run.flags(), "--python", str(Path(__file__).resolve()),
                       "--", "--census-child", variant, str(scene), str(result)]
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("scenario deadline reached")
                run.launch(work, "mixar", command, min(remaining, TIMEOUT), gpu=True)
                data = json.loads(result.read_text(encoding="utf-8"))
                if data["variant"] != variant:
                    raise ValueError("wrong variant")
                rate = report(data)
                rates[variant] = rate
            except Exception as exc:
                print("FAIL", variant, exc)
                failed = True
            finally:
                if (work / "app.log").exists():
                    shutil.copyfile(work / "app.log", out / (variant + ".log"))
    # Closing any window leaves handles behind, and an open replaces the chat window.
    # Only growth beyond that of a plain window belongs to the file open.
    if {"normal", "extra_window"} <= rates.keys() and rates["normal"] > rates["extra_window"] + .5:
        print("FAIL a file open leaves more handles than a closed window")
        failed = True
    return int(failed)


if __name__ == "__main__":
    if "--census-child" in sys.argv:
        # Blender replaces __main__ on load. Keep the timer and its globals in a module.
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import windows_open_handles_e2e
        windows_open_handles_e2e.child(*sys.argv[sys.argv.index("--census-child") + 1:])
    else:
        sys.exit(main())
