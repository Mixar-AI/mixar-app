# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check graph work per destination, including non-median regressions."""
import pytest

from graph_metrics import compare, steps


def sample(direction, index, ids, result="patch"):
    return f"""GRAPH_BEGIN {direction} {index}
MIXAR_DEG result={result} full_ms=8.5 total_ms=9
MIXAR_DEG_EVAL evaluated_ids={ids}
MIXAR_DEG_EVAL path=sparse flush_ms=2.5 eval_ms=4
MIXAR_DEG_EVAL clear_ms=0.1 ids=500
GRAPH_STEP {direction} {index} 17.5 1 1
"""


def test_full_build_is_distinct_from_patch_and_recalc_is_not_evaluation():
    rows = steps(sample("undo", 0, 3) + sample("redo", 1, 2, "full"), 1)
    assert rows["undo", 0] == dict(wall_ms=17.5, relations=1, builds=0, build_ms=0,
                                   relations_ms=9, evaluations=1, evaluated_ids=3,
                                   flush_ms=2.5, eval_ms=4)
    assert rows["redo", 1]["build_ms"] == 8.5
    compare(rows, rows)


@pytest.mark.parametrize("change", [sample("redo", 1, 1, "full"), sample("redo", 1, 3)])
def test_one_step_regression_fails_even_with_equal_medians(change):
    log = "".join(sample(key, i, 2) for key in ("undo", "redo") for i in range(3))
    with pytest.raises(AssertionError, match="redo"):
        compare(steps(log, 3), steps(log.replace(sample("redo", 1, 2), change), 3))


@pytest.mark.parametrize("missing", ["evaluated_ids", "MIXAR_DEG result", "path=sparse", "GRAPH_STEP"])
def test_missing_trace_is_not_zero_work(missing):
    log = sample("undo", 0, 1) + sample("redo", 1, 1)
    with pytest.raises(AssertionError):
        steps("\n".join(line for line in log.splitlines() if missing not in line), 1)


def test_viewport_ignores_other_graphs():
    log = sample("undo", 0, 1) + sample("redo", 1, 1)
    foreign = "".join(f"MIXAR_DEG result=full reason={why} total_ms=1\n"
                      for why in ("render", "inactive", "worker", "foreign"))
    assert steps(log.replace("GRAPH_STEP", foreign + "GRAPH_STEP"), 1) == steps(log, 1)
