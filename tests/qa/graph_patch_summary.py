# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native trace aggregation and coverage checks for the graph replay."""

import collections
from pathlib import Path
import runpy
import statistics

EDITS = runpy.run_path(str(Path(__file__).with_name("graph_patch_edits.py")))


def summary(lines, mode, baseline=False, background=True):
    counts = collections.Counter()
    seen = set()
    refused = set()
    timings = collections.defaultdict(list)
    hits, noops = set(), set()
    case = None
    over_budget = []
    ratios = collections.deque(maxlen=10)
    property_refusals = set()
    for line in lines:
        if line.startswith("MIXAR_DEG_EVAL "):
            assert "result=mismatch" not in line and "result=invalid" not in line, line
        if line.startswith("PATCH_CASE "):
            case = line.split()[1]
            seen.add(case)
        if case and line.startswith("MIXAR_VIS result="):
            fields = dict(field.split("=", 1) for field in line.split()[1:])
            timings["visibility_" + fields["result"]].append(float(fields["ms"]))
        if line.startswith("MIXAR_DEG result="):
            fields = dict(field.split("=", 1) for field in line.split()[1:])
            if not case and fields["reason"] != "mismatch":
                continue
            counts[fields["reason"]] += 1
            if fields.get("noop") == "1":
                noops.add(case)
            if case in {"edit_parent_set", "edit_parent_clear", "edit_bevel_add",
                        "edit_bevel_remove", "edit_assign", "edit_restore", "edit_combined",
                        "edit_reverse"} and fields["result"] == "patch" and not baseline:
                assert int(fields["replaced"]) > 0, case
            if fields["reason"] == "property_links":
                property_refusals.add(case)
            if mode == "verify" and not baseline:
                assert fields["reason"] not in {"budget", "backoff"}
            for key in ("retire_ms", "restore_ms", "finalize_ms", "residual_ms", "release_ms",
                        "cow_ms", "build_ms", "audit_wait_ms", "cow_walks", "replaced", "capture_ms", "compare_ms", "refusal_ms",
                        "full_ms", "probe_ids", "sync_ms",
                        "capture_ns_per_id", "captured_ids", "opening_ms", "opening_capture_ms"):
                if key in fields:
                    timings[fields["result"] + "_" + key].append(float(fields[key]))
            if fields.get("cached") == "1":
                assert float(fields["capture_ms"]) == 0
            fraction = 0
            if fields["result"] == "full":
                full = float(fields.get("full_ms", 0))
                if full and "refusal_ms" in fields:
                    refused_ms = float(fields["refusal_ms"])
                    timings["refusal_pct"].append(100 * refused_ms / full)
                    if not float(fields.get("opening_ms", 0)) or fields["reason"] != "baseline":
                        fraction = refused_ms / full
                elif "capture_ms" in fields:
                    timings["refusal_lower_bound"].append(float(fields["capture_ms"]))
            ratios.append(fraction)
            if len(ratios) == 10 and sum(ratios) >= 0.30:
                over_budget.append((case, sum(ratios) * 10))
            if fields["result"] == "patch":
                if "compare_ms" in fields:
                    timings["capture_compare"].append(float(fields["capture_ms"]) +
                                                      float(fields["compare_ms"]))
                hits.add(case)
                timings["patch"].append(float(fields["patch_ms"]))
                timings["native_" + case].append(float(fields["patch_ms"]))
            else:
                refused.add(case)
            timings[fields["result"] + "_total"].append(float(fields["total_ms"]))
        if line.startswith("PATCH_TIME "):
            _, name, elapsed = line.split()
            timings["wall_" + name].append(float(elapsed))
            case = None
    print("native updates", sum(counts.values()), "patched", counts["ok"],
          "refusals", dict(counts - collections.Counter(ok=counts["ok"])))
    for name, samples in sorted(timings.items()):
        unit = "%" if name.endswith("_pct") else ("" if name.endswith(("_ids", "_replaced", "_walks")) else "ms")
        if name.endswith("_per_id"):
            unit = "ns/ID"
        print(f"{name:25s} n={len(samples)} median={statistics.median(samples):.3f} "
              f"max={max(samples):.3f} {unit}")
    assert counts and not counts["mismatch"], counts
    if baseline:
        assert counts["budget"] and not hits, ("Did not reproduce budget starvation", counts)
        return
    if over_budget:
        print("PATCH_BUDGET_EXCEEDED", over_budget)
    if mode != "full":
        EDITS["validate"](hits, seen, noops, refused, timings, mode, "artist_baseline" in seen, background)
    if mode == "full":
        assert not hits and counts["forced"]
    elif "artist_baseline" in seen:
        required = {parent + "_" + edit for parent in ("animated_parent", "root_parent")
                    for edit in ("linked", "duplicate", "delete_linked", "delete")}
        required |= {"hidden_add", "excluded_add", "hidden_delete", "excluded_delete"}
        assert not (required - hits), required - hits
        assert "opaque_edit" in hits and "opaque_edit" not in refused
        assert "artist_recovery" in hits
        assert {"property_neighbor", "cache_recovery", "property_recovery"} <= hits
        changes = {"property_edit", "install_blocker", "clear_blocker"}
        assert changes <= property_refusals and not changes & hits
        if timings["patch_probe_ids"]:
            assert max(timings["patch_probe_ids"]) < 251, "Property roots leaked into probe"
        if mode == "trace":
            assert timings["refusal_pct"], "Missing native refusal timings"
            assert not over_budget, over_budget
            assert timings["capture_compare"] and statistics.median(timings["capture_compare"]) < 40
            original = [ms for label in required for ms in timings["native_" + label]]
            assert statistics.median(original) <= 30, statistics.median(original)
    else:
        required = {"linked", "duplicate", "delete_linked", "delete", "add", "middle_delete",
                    "subtree_add", "subtree_delete"}
        required |= seen & {"batch_add", "batch_delete", "multi_add", "multi_delete",
                            "opaque_neighbor", "shared_shader"}
        assert not required - hits, ("No patch for", required - hits)
        if "opaque_edit" in seen:
            assert "opaque_edit" in hits and "opaque_edit" not in refused, hits
