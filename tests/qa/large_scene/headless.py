# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare paths in fresh background processes. Pass the Dev executable and fixture paths."""
import argparse
import ast
import csv
import json
from pathlib import Path
import re
from statistics import median
import subprocess
import tempfile

import graph_metrics
import run

HERE = Path(__file__).resolve().parent


def phases(log):
    result = {}
    sections = log.split("BEGIN_MOVE 1\n", 1)[1].split("BEGIN_WALKS", 1)
    undo, redo = sections[1].split("BEGIN_REDO", 1)
    for key, part in (("push", sections[0]), ("undo", undo), ("redo", redo.split("END_WALKS")[0])):
        values = {}
        for line in part.splitlines():
            if not line.startswith(("UNDO_PROFILE ", "MIXAR_UNDO_ENCODE ")):
                continue
            for name, value in re.findall(r"(\w+)=(\d+(?:\.\d+)?)", line):
                if name == "ms":
                    name = line.split()[1]
                if name.endswith("_ms") or "=" not in line.split()[1] or name in {
                        "pins", "chunks", "pin_tables", "stream_bytes", "shared_headers", "shared_pins",
                        "parallel_users", "owned", "apportioned", "header_pages", "step_headers", "fallback", "reused_objects"}:
                    values.setdefault(name, []).append(float(value))
        result[key] = {name: round(median(items), 3) for name, items in values.items()}
    return result


def outliner_costs(log, mode):
    moved = log.split("BEGIN_REALLOCATED", 1)[1].split("END_REALLOCATED", 1)[0]
    # Include the first build after each verified change of ID addresses.
    reads = [part.split("OUTLINER_BUILD ms=", 1) for part in moved.split("REALLOCATED ")[1:]]
    assert len(reads) == 10
    values = log.split("BEGIN_VALUES", 1)[1].split("END_VALUES", 1)[0]
    children = log.split("BEGIN_CHILDREN", 1)[1].split("END_CHILDREN", 1)[0]
    print("Outliner reallocated median ms", median(float(s.splitlines()[0]) for _, s in reads))
    if mode == "new":
        for case, kind, section, count in (("values", "retain", values, 54),
                                           ("reallocated", "retain", "\n".join(s for s, _ in reads), 10),
                                           ("children", "decline", children, 6)):
            checks = list(map(float, re.findall(rf"OUTLINER_CHECK {kind} ms=([0-9.]+)", section)))
            assert len(checks) == count
            print(case, kind, "check median ms", median(checks), "max", max(checks), "n", count)


def measure(binary, scene, mode, folder, burst=False, reader=False, bystander=None):
    folder.mkdir()
    env = run.profile(folder, "mixar")
    flag = "0" if mode == "old" else "1"
    check = str(int(mode == "verify"))
    env.update(MIXAR_UNDO_PROFILE="1", MIXAR_OUTLINER_PROFILE="1", MIXAR_UNDO_PAGE_PROBE=flag,
               MIXAR_OUTLINER_RETAIN=flag, MIXAR_UNDO_VERIFY=check, MIXAR_OUTLINER_VERIFY=check)
    command = [binary, "-b", *run.flags(), str(scene), "-P", str(HERE.parent / "undo_capture_boundary_e2e.py"),
               "--", "--measure"]
    env["MIXAR_UNDO_WALK"] = flag
    env["MIXAR_UNDO_VERIFY_USERS"] = check
    env["MIXAR_UNDO_GRAPH"] = {"old": "eager", "previous": "0", "verify": "verify"}.get(mode, "1")
    env.update(MIXAR_DEG_TRACE="1", MIXAR_DEG_EVAL_TRACE="1")
    if burst:
        command = [binary, "-b", *run.flags(), str(scene), "-P", str(HERE / "burst.py")]
        if reader or bystander:
            command.append("--")
        if reader:
            command.append("--reader")
        if bystander:
            command.extend(["--bystander", bystander])
    proc = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, timeout=600)
    log = proc.stdout
    (folder / "profile.log").write_text(log)
    assert not proc.returncode and "HEADLESS_MEDIAN_MS" in log, log[-1800:]
    print(scene.name, mode, *[line for line in log.splitlines() if line.startswith("HEADLESS_")], flush=True)
    data = phases(log)
    count = 20 if burst else 10
    rows = graph_metrics.steps(log, count)
    graph_metrics.report(folder, rows, data)
    if bystander and mode in {"new", "verify"}:
        if bystander != 'OBJECT':
            _, start, guarded = log.partition("MODE_GUARD_BEGIN")
            guarded, end, _ = guarded.partition("MODE_GUARD_END")
            assert start and end
            passes = [line for line in guarded.splitlines() if graph_metrics.viewport_relation(line)]
            assert len(passes) >= 2
            for line in passes:
                assert "result=patch reason=ok " in line, line
        for key, row in rows.items():
            assert row["builds"] == 0 and row["relations"] == int(reader), (key, row)
        if mode == "verify":
            assert log.count("UNDO_SESSIONS result=ok") >= 2 * count
    if mode in {"new", "verify"}:
        control = folder.with_name(folder.name.split("-")[0] + "-old") / "profile.log"
        graph_metrics.compare(graph_metrics.steps(control.read_text(), count), rows)
    data["wall_ms"] = ast.literal_eval(log.split("HEADLESS_MEDIAN_MS ", 1)[1].splitlines()[0])
    print(json.dumps(data, sort_keys=True), flush=True)
    if mode == "verify" and not reader:
        assert "UNDO_USERS errors=0" in log and not re.search(r"UNDO_USERS errors=[1-9]", log)
    if burst:
        if reader:
            assert log.count("UNDO_PROFILE batch_publish ") >= 40
        assert "result=mismatch" not in log
        if mode in {"new", "verify"}:
            def evaluated(raw):
                return json.loads(raw.split("BURST_EVALUATED ", 1)[1].splitlines()[0])
            assert evaluated(log) == evaluated(control.read_text())
            assert log.count("GRAPH_STEP ") == 40
        if mode == "new":
            walks = log.split("BEGIN_WALKS", 1)[1].split("END_WALKS", 1)[0]
            assert "UNDO_PROFILE history_index " not in walks
            if not reader and "MIXAR_DEG_EVAL scene=delta" in walks:
                assert len(re.findall(r"MIXAR_DEG_EVAL scene=delta .* targets=1 ", walks)) == 40
        if mode == "verify":
            assert "first read (0, 0)" in log
            if not reader:
                assert log.count("MIXAR_DEG_EVAL stage=scene result=ok") >= 40
            assert "INTERMEDIATE_READER_OK" in log
            assert "UNDO_HISTORY_SNAPSHOT result=ok" in log and "UNDO_OWNER_TRACE result=ok" in log
            assert all("result=ok" in line for line in log.splitlines() if line.startswith("MIXAR_UNDO_ENCODE "))
        for key in ("undo", "redo"):
            assert "post_callbacks" in data[key], data[key]
        return data
    if "BEGIN_VALUES" in log:
        if mode != "verify":
            outliner_costs(log, mode)
        if mode == "old":
            reasons = re.findall(r"OUTLINER_PROFILE full reason=(\w+)", log)
            print("Outliner refusals", sorted(set(reasons)), flush=True)
            assert "disabled" in reasons
    if mode == "new" and "BEGIN_VALUES" in log:
        for direction in ("undo", "redo"):
            assert data[direction].get("shared_headers", 0) > 0, data[direction]
    if mode != "old":
        leaves, invalid = log.split("BEGIN_LEAVES", 1)[1].split("END_LEAVES", 1)
        invalid = invalid.split("END_INVALIDATIONS", 1)[0]
        assert invalid.count("OUTLINER_PROFILE full reason=") >= 3 and "reason=verify" not in invalid
        if "BEGIN_VALUES" in log:
            moved = log.split("BEGIN_REALLOCATED", 1)[1].split("END_REALLOCATED", 1)[0]
            assert moved.count("REALLOCATED ") == 10
            assert moved.count("OUTLINER_PROFILE retain") == 15
            if mode == "verify":
                assert moved.count("MIXAR_OUTLINER_RETAIN result=ok") == 15
            values = log.split("BEGIN_VALUES", 1)[1].split("END_VALUES", 1)[0]
            assert values.count("OUTLINER_PROFILE retain") == 54, values[-1800:]
            if mode == "new":
                assert "OUTLINER_PROFILE full" not in values
            if mode == "verify":
                assert values.count("MIXAR_OUTLINER_RETAIN result=ok") == 54
            children = log.split("BEGIN_CHILDREN", 1)[1].split("END_CHILDREN", 1)[0]
            assert children.count("OUTLINER_PROFILE full") == 6 and "reason=verify" not in children
            pose = log.split("BEGIN_POSE", 1)[1].split("END_POSE", 1)[0]
            assert pose.count("OUTLINER_PROFILE retain") == 1, pose[-1200:]
            if mode == "new":
                timings = list(map(float, re.findall(r"OUTLINER_BUILD ms=([0-9.]+)", values)))
                assert len(timings) == 54
                print("Outliner median ms", median(timings), "max", max(timings),
                      "at or over 5 ms", sum(ms >= 5 for ms in timings))
        assert leaves.count("OUTLINER_PROFILE patch") == 20, leaves[-1400:]
    if mode == "verify":
        checks = [line for line in log.splitlines() if line.startswith(("MIXAR_UNDO_ENCODE ",
                  "MIXAR_OUTLINER_RETAIN ", "UNDO_INVENTORY ", "UNDO_HISTORY_SNAPSHOT ", "UNDO_OWNER_TRACE "))]
        assert checks and all("result=ok " in line + " " for line in checks), checks
        assert "MIXAR_OUTLINER_UNCHANGED " in log and "MIXAR_OUTLINER_PATCH " in log
        assert re.search(r"shared_headers=[1-9]", log)
        if "BEGIN_VALUES" in log:
            assert "UNDO_HISTORY_SNAPSHOT result=ok" in log
            assert "result=mismatch" not in log
    return data


def compare_paths(args, root, reader):
    root.mkdir(parents=True, exist_ok=True)
    print("Profiles", root, flush=True)
    with (root / "phases.csv").open("x", newline="") as csv_file:
        writer = csv.writer(csv_file)
        columns = ["fixture", "operation", "metric", "old_median", "new_median"]
        if args.burst:
            columns.append("previous_median")
        writer.writerow(columns)
        for i, scene in enumerate(args.scenes):
            if args.burst:
                previous = measure(args.binary, scene.resolve(), "previous", root / f"{i}-previous", True, reader, args.bystander)
            a, b = (measure(args.binary, scene.resolve(), mode, root / f"{i}-{mode}", args.burst, reader, args.bystander)
                    for mode in ("old", "new"))
            for key in a:
                names = a[key].keys() | b[key].keys()
                if args.burst:
                    names |= previous[key].keys()
                for name in sorted(names):
                    row = [scene.name, key, name, a[key].get(name), b[key].get(name)]
                    if args.burst:
                        row.append(previous[key].get(name))
                    writer.writerow(row)
            csv_file.flush()
            if args.verify:
                measure(args.binary, scene.resolve(), "verify", root / f"{i}-verify", args.burst, reader, args.bystander)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=run.executable)
    parser.add_argument("scenes", nargs="+", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--burst", action="store_true", help="compare move and forced-reader walks")
    parser.add_argument("--reader", action="store_true", help="only run the forced-reader burst")
    parser.add_argument("--bystander", help="keep this mode active during both burst workloads")
    args = parser.parse_args()
    if args.bystander:
        args.burst = True
    if args.reader and not args.burst:
        parser.error("--reader requires --burst")
    root = args.out or Path(tempfile.mkdtemp())
    compare_paths(args, root, args.reader)
    if args.burst and not args.reader:
        compare_paths(args, root / "reader", True)
