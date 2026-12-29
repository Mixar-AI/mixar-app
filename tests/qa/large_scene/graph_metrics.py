# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Join synchronous viewport traces to their enclosing Python operator calls."""
import csv
from statistics import median


def viewport_relation(line):
    if not line.startswith("MIXAR_DEG result="):
        return False
    return not any(f"reason={reason}" in line.split()
                   for reason in ("render", "worker", "inactive", "foreign"))


def steps(log, per_direction):
    rows = {}
    current = None
    for line in log.splitlines():
        if line.startswith("GRAPH_BEGIN "):
            assert current is None, (current, line)
            _, key, index = line.split()
            current = (key, int(index))
            relations, evaluations, ids = [], [], []
        elif current is None:
            continue
        elif viewport_relation(line):
            row = dict(pair.split("=", 1) for pair in line.split()[1:])
            assert row["result"] in ("full", "patch"), row
            relations.append(row)
        elif line.startswith("MIXAR_DEG_EVAL path="):
            evaluations.append(dict(pair.split("=", 1) for pair in line.split()[1:]))
        elif line.startswith("MIXAR_DEG_EVAL evaluated_ids="):
            ids.append(int(line.split("=")[1]))
        elif line.startswith("GRAPH_STEP "):
            _, key, index, wall, *counts = line.split()
            assert current == (key, int(index)) and current not in rows, line
            if counts:
                assert list(map(int, counts)) == [len(evaluations), len(relations)], (current, line)
            assert len(ids) == len(evaluations) == 1 and ids[0] > 0, (current, ids, evaluations)
            rows[current] = dict(
                wall_ms=float(wall),
                relations=len(relations),
                builds=sum(r["result"] == "full" for r in relations),
                build_ms=sum(float(r.get("full_ms", r["total_ms"])) for r in relations
                             if r["result"] == "full"),
                relations_ms=sum(float(r["total_ms"]) for r in relations),
                evaluations=len(evaluations),
                evaluated_ids=sum(ids),
                flush_ms=sum(float(r["flush_ms"]) for r in evaluations),
                eval_ms=sum(float(r["eval_ms"]) for r in evaluations),
            )
            current = None
    assert current is None and len(rows) == 2 * per_direction
    for direction in ("undo", "redo"):
        assert sum(k == direction for k, _ in rows) == per_direction
    return rows


def compare(control, candidate):
    assert control.keys() == candidate.keys()
    for step, old in control.items():
        new = candidate[step]
        for metric in ("builds", "evaluated_ids"):
            assert new[metric] <= old[metric], (step, metric, old, new)


def report(folder, rows, data):
    with (folder / "graph.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["operation", "index", *next(iter(rows.values()))])
        for (direction, index), values in rows.items():
            writer.writerow([direction, index, *values.values()])
    for direction in ("undo", "redo"):
        group = [row for (key, _), row in rows.items() if key == direction]
        for metric in group[0]:
            data[direction][metric] = round(median(row[metric] for row in group), 4)
