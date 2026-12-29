# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run a common windowed workload. Example: run.py --stock blender --mixar ./mixar --quick --out baseline"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile

if __package__:
    from .bench_metrics import CASES, GROUPS, METRICS
else:
    from bench_metrics import CASES, GROUPS, METRICS

HERE = Path(__file__).resolve().parent


def executable(value):
    path = Path(shutil.which(value) or value).resolve()
    if path.suffix.lower() == ".app":
        path = path / "Contents" / "MacOS" / path.stem
    if not path.is_file():
        raise argparse.ArgumentTypeError(f"not an executable file: {path}")
    return str(path)


def options(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--stock", type=executable)
    p.add_argument("--mixar", type=executable, help="also runs bare unless --modes excludes it")
    p.add_argument("--modes", nargs="+", choices=("stock", "bare", "mixar"))
    p.add_argument("--scene", type=Path, help="existing .blend, otherwise generated once")
    p.add_argument("--out", required=True, type=Path, help="new results directory")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--timeout", type=float, default=600, help="seconds per process")
    p.add_argument("--cases", nargs="+", default=list(CASES), choices=CASES)
    p.add_argument("--quick", action="store_true", help="small fixture and shorter observation windows")
    p.add_argument("--rendered", action="store_true", help="Cycles viewport for mouse_move")
    p.add_argument("--gpu", action="store_true",
                   help="hardware OpenGL and CUDA Cycles (on Linux wrap run.py in `vglrun -d egl`)")
    p.add_argument("--gpu-backend", choices=("opengl", "vulkan"),
                   default="opengl" if sys.platform.startswith("linux") else None,
                   help="viewport backend; the app's own default when omitted")
    for key in ("objects", "polygons", "materials", "packed-mb"):
        p.add_argument("--" + key, type=int)
    for key in ("two-scenes", "no-parents", "small", "production"):
        p.add_argument("--" + key, action="store_true")
    args = p.parse_args(argv)
    if not args.modes:
        args.modes = (["stock"] if args.stock else []) + (["bare", "mixar"] if args.mixar else [])
    if not args.modes or any(not (args.stock if m == "stock" else args.mixar) for m in args.modes):
        p.error("provide --stock and/or --mixar for selected modes")
    if args.repeat < 1 or not math.isfinite(args.timeout) or args.timeout <= 0:
        p.error("positive repeat and timeout required")
    if any(len(seq) != len(set(seq)) for seq in (args.cases, args.modes)):
        p.error("duplicate cases or modes")
    args.out = args.out.resolve()
    if args.out.exists():
        p.error("--out must be a new directory")
    if args.scene:
        args.scene = args.scene.resolve()
        if not args.scene.is_file() or args.scene.suffix.lower() != ".blend":
            p.error("--scene must be an existing .blend")
        if fixture_flags(args, quick=False):
            p.error("generator options cannot accompany --scene")
    return args


def fixture_flags(args, quick=True):
    flags = ["--small"] if args.small or (quick and args.quick) else []
    for key in ("objects", "polygons", "materials", "packed_mb", "two_scenes", "no_parents", "production"):
        val = getattr(args, key)
        if val is not None and val is not False:
            flags.append("--" + key.replace("_", "-"))
            if val is not True:
                flags.append(str(val))
    return flags


def profile(root, mode, gpu=False):
    home = root / "home"
    profile = root / "profile"
    tmp = root / "tmp"
    boot = root / "boot"
    for path in (home, profile / "config", profile / "datafiles/mixar", tmp, boot,
                 profile / "scripts", profile / "extensions", home / "AppData/Local", home / "AppData/Roaming"):
        path.mkdir(parents=True, exist_ok=True)
    (profile / "datafiles/mixar/onboarding_seen.json").write_text(
        json.dumps({"seen": True, "users_seen": []}), encoding="utf-8")
    shutil.copyfile(HERE / "offline_boot.py", boot / "sitecustomize.py")
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("PYTHON", "BLENDER_", "MIXAR_", "LARGE_SCENE_"))}
    if sys.platform.startswith("linux"):
        if "XAUTHORITY" not in env and (Path.home() / ".Xauthority").exists():
            env["XAUTHORITY"] = str(Path.home() / ".Xauthority")
        env.update(WAYLAND_DISPLAY="", **({} if gpu else {"LIBGL_ALWAYS_SOFTWARE": "1"}))
    env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    env["LARGE_SCENE_GPU"] = "1" if gpu else ""
    for prefix in ("BLENDER_USER_", "MIXAR_USER_"):
        env[prefix + "RESOURCES"] = str(profile)
        for sub in ("config", "datafiles", "scripts", "extensions"):
            env[prefix + sub.upper()] = str(profile / sub)
    env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / "AppData/Roaming"),
               LOCALAPPDATA=str(home / "AppData/Local"), XDG_CONFIG_HOME=str(home / ".config"),
               XDG_DATA_HOME=str(home / ".local/share"), XDG_CACHE_HOME=str(home / ".cache"),
               TMP=str(tmp), TEMP=str(tmp), TMPDIR=str(tmp), PYTHONPATH=str(boot),
               PYTHONNOUSERSITE="1", PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1",
               PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring", LARGE_SCENE_MODE=mode,
               MIXAR_OPERATION_HISTORY_DIR=str(root / "history"), MIXAR_QA="1", MIXAR_QA_OUT=str(root),
               MIXAR_STALL_LOG=str(root / "stalls.jsonl"), MIXAR_STALL_THRESHOLD_MS="100")
    return env


def launch(root, mode, command, timeout, gpu=False):
    env = profile(root, mode, gpu)
    (root / "command.json").write_text(json.dumps(command), encoding="utf-8")
    print("Running", root.name, flush=True)
    with (root / "app.log").open("wb") as log:
        if os.name == "nt":
            if str(HERE.parent) not in sys.path:
                sys.path.insert(0, str(HERE.parent))
            from qa_child import owned
            with owned(command, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT) as proc:
                code = proc.wait(timeout=timeout)
        else:
            proc = subprocess.Popen(command, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
                                    start_new_session=True)
            try:
                code = proc.wait(timeout=timeout)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait(timeout=10)
                raise
    if code:
        raise RuntimeError(f"app exited with {code}")


def flags():
    return ["--factory-startup", "--disable-autoexec", "--offline-mode",
            "--python-use-system-env", "--python-exit-code", "1"]


def scene_file(args):
    if args.scene:
        digest = hashlib.sha256()
        with args.scene.open("rb") as f:
            for chunk in iter(lambda: f.read(4 << 20), b""):
                digest.update(chunk)
        return args.scene, {"sha256": digest.hexdigest()}
    flags_gen = fixture_flags(args)
    path = args.out / "fixture.blend"
    mode = "stock" if args.stock else "bare"
    launch(args.out / "generate", mode, [args.stock or args.mixar, "-b", *flags(), "--python",
           str(HERE / "make_scene.py"), "--", "--out", str(path), *flags_gen], args.timeout)
    if not path.is_file() or not path.stat().st_size:
        raise ValueError("no generated .blend")
    return path, {"generator": flags_gen, "source": hashlib.sha256((HERE / "make_scene.py").read_bytes()).hexdigest()}


def jobs(args):
    for repeat in range(1, args.repeat + 1):
        for group, available in GROUPS.items():
            cases = [c for c in available if c in args.cases]
            if cases:
                for mode in args.modes:
                    yield repeat, group, mode, cases


def windowed(args, scene, root, group, mode, cases, **options):
    root.mkdir()
    job = dict(root=str(root), mode=mode, cases=cases, quick=args.quick,
               scene=str(scene), rendered=args.rendered, **options)
    path = root / "job.json"
    exe = args.stock if mode == "stock" else args.mixar
    command = [exe, *flags(), "-p", "10", "10", "1280", "800"]
    if args.gpu_backend:
        command.extend(["--gpu-backend", args.gpu_backend])
    if group == "input":
        command.append("--enable-event-simulate")
    command.extend(["--python", str(HERE / "run_case.py"), "--", str(path)])
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        command = ["xvfb-run", "-a", "-s", "-screen 0 1440x900x24", *command]
    # An ordinary quit writes another complete copy. Keep the measured outputs
    # and logs, reclaim the private session temp directory after this process.
    with tempfile.TemporaryDirectory(dir=root, prefix="session-") as tmp:
        job["tmp"] = tmp
        path.write_text(json.dumps(job), encoding="utf-8")
        try:
            launch(root, mode, command, args.timeout, args.gpu)
        finally:
            for crash in Path(tmp).glob("*.crash.txt"):
                shutil.copyfile(crash, root / crash.name)


def group_run(args, scene, root, group, mode, cases):
    windowed(args, scene, root, group, mode, cases)
    rows = [json.loads(line) for line in (root / "cases.jsonl").read_text(encoding="utf-8").splitlines()]
    if [r["case"] for r in rows] != cases or not (root / "complete").is_file():
        raise ValueError(f"missing completion or cases, got {[r['case'] for r in rows]}")
    for r in rows:
        needs_file = r["case"] in ("save_copy", "autosave") or (
            mode == "mixar" and r["case"] in ("prompt_checkpoint", "recovery_point"))
        if needs_file and (r["landed_ms"] is None or r["output_bytes"] <= 0):
            raise ValueError(f"missing write: {r['case']}")
        if (r["mode"] != mode or r["samples"] < 1 or r["ticks"] < 1 or
                any(not math.isfinite(r[k]) or r[k] < 0 for k in METRICS
                    if k != "landed_ms" or r[k] is not None)):
            raise ValueError(f"bad samples: {r['case']}")
    return rows


def summarize(rows):
    result = {}
    for r in rows:
        result.setdefault(r["case"], {}).setdefault(r["mode"], []).append(r)
    for builds in result.values():
        for mode, samples in builds.items():
            summary = {"runs": len(samples)}
            for k in METRICS:
                values = [r[k] for r in samples if r[k] is not None]
                summary[k] = statistics.median(values) if values else None
            builds[mode] = summary
        if "stock" in builds:
            for item in builds.values():
                item["vs_stock"] = {k: item[k] / builds["stock"][k]
                                    if builds["stock"][k] and item[k] is not None else None for k in METRICS}
    return result


def fmt(value):
    return "—" if value is None else f"{value:.2f}"


def report(data):
    lines = ["# Large scene benchmark", "", "Median across runs. Times in ms, memory and output in MiB.",
             "", "| Case | Build | N | Gap | × stock | Frozen | p50 | p95 | × stock | CPU % | RSS | Peak | Output | Landed |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for case, builds in data["summary"].items():
        for mode, r in builds.items():
            ratios = r.get("vs_stock", {})
            vals = [r["longest_gap_ms"], ratios.get("longest_gap_ms"), r["frozen_ms"], r["p50_ms"],
                    r["p95_ms"], ratios.get("p95_ms"), r["cpu_pct"], r["rss_mb"], r["peak_rss_mb"],
                    r["output_bytes"] / 2**20, r["landed_ms"]]
            lines.append(f"| {case} | {mode} | {r['runs']} | " + " | ".join(map(fmt, vals)) + " |")
    for error in data["failures"]:
        lines.append("\n**FAILED** " + error)
    return "\n".join(lines) + "\n"


def main(argv=None):
    args = options(argv)
    args.out.mkdir(parents=True)
    data = dict(platform=platform.platform(), stock=args.stock, mixar=args.mixar,
                quick=args.quick, rendered=args.rendered, repeat=args.repeat,
                cases=args.cases, modes=args.modes, rows=[], failures=[])
    try:
        scene, data["fixture"] = scene_file(args)
        data.update(scene=str(scene), scene_bytes=scene.stat().st_size)
    except Exception as exc:
        data["failures"].append(f"fixture failed ({exc}), no cases ran. See generate/app.log")
    else:
        for repeat, group, mode, cases in jobs(args):
            root = args.out / f"{repeat:02d}-{mode}-{group}"
            try:
                rows = group_run(args, scene, root, group, mode, cases)
                data["rows"].extend(dict(r, repeat=repeat, directory=root.name) for r in rows)
            except Exception as exc:
                error = f"{root.name} invalid ({exc}), see {root.name}/app.log. Excluded {', '.join(cases)}"
                print("FAILED", error, file=sys.stderr, flush=True)
                data["failures"].append(error)
    data["summary"] = summarize(data["rows"])
    table = report(data)
    (args.out / "results.json").write_text(json.dumps(data, indent=2, allow_nan=False), encoding="utf-8")
    (args.out / "results.md").write_text(table, encoding="utf-8")
    print(json.dumps({"summary": data["summary"], "failures": data["failures"]}, allow_nan=False))
    print(table)
    return int(bool(data["failures"]))


if __name__ == "__main__":
    sys.exit(main())
