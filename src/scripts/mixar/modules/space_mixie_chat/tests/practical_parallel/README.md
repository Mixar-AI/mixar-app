<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# Practical parallel bpy benchmark

Fixed modeling workloads for the experimental Mixar parallel runner. Run this
from Terminal using system Python, **not** inside Blender's Python console.
No third-party Python packages are required to run the benchmark.

## Workloads

| Case | Useful work | Independent correctness checks |
|---|---|---|
| terrain | Ten detailed, six-frequency terrain tiles | Object names, topology counts, placement, full geometry comparison |
| products | Ten dense fluted product bodies with closed ends | Vertex/edge/face counts, transforms, full geometry comparison |
| city | Ten blocks containing many separate building shells in each mesh | Building geometry counts, placement, full geometry comparison |
| materials | Ten groups of procedural material cards | Five nodes/four links per material, parameters, graph and mesh parity |
| shared_mesh | Workers translate one mesh used by two linked objects | Every vertex moves by the sum of all updates; linked data remains shared |

There are no artificial busy loops or time-budgeted jobs. The shared-mesh case
checks conflicting writes; it is deliberately not a speedup target.

## Quick correctness check

From this directory:

```bash
python3 run.py \
  --mixar /Users/satyam/mixar-src/mixar-texture-painting/build/Dev-parallel-python-development/bin/Mixar.app \
  --out "$HOME/Desktop/mixar-parallel-smoke-01" \
  --profile smoke --jobs 2 --warmups 0 --repeats 1
```

Use a **new output directory** for every invocation. Existing directories are
never overwritten. Open `report.html` when finished. Each result also includes
its source scripts, command, logs, receipts, verification JSON and editable scene.

## Meaningful performance run

Wait until builds, renders, other benchmarks and CPU-heavy applications finish.
Use the same power settings for all runs. Keep your interactive test app idle.

```bash
python3 run.py \
  --mixar /Users/satyam/mixar-src/mixar-texture-painting/build/Dev-parallel-python-development/bin/Mixar.app \
  --out "$HOME/Desktop/mixar-parallel-standard-01" \
  --profile standard --jobs 10 --warmups 1 --repeats 3 --render
```

This creates fresh background processes; it does not operate your open scene,
replace an app, build code, or change preferences in your ordinary resource
directory. Do not rebuild the selected executable during the run. Its hash is
checked before/after; a changed executable invalidates the report.

Add `--stock /Applications/Blender.app` for an optional normal-Blender reference.
Executable files and macOS app bundles are accepted. The primary comparison is
**the same worker batch with the GIL enabled (`gil`) versus disabled (`nogil`)**.
Both modes use the same isolated source CLI, executable, manifest, fixture,
worker count, cancellation instrumentation, publication, undo and save path.
Normal Main-thread execution (`main`) is always retained as a separate reference;
its startup and script timing boundaries differ, so it never supplies a speedup
numerator. Stock Blender is also separate because runtime and shader schema
differences can affect both timing and scene equivalence. No worker CPU clock
is required, so the baseline does not depend on `time.thread_time`.

Use `--cases terrain products` to focus a run, `--profile heavy` for larger
meshes, or `--prepare-only` to inspect the generated scripts without launching
any applications. `--timeout` is the batch deadline, capped at 300s;
the process watchdog adds 60s for initialization and saving. Single-job tests
are useful diagnostics, but keep the same job count for performance comparisons.

## How to read the result

- **Scene parity must pass before any speedup is shown.** Every saved scene is
  reopened independently. Object names, counts, transforms, material values,
  node links and full mesh geometry are compared. Coordinates are quantized to
  1e-5 for cross-run comparison; independent invariants also check intended output.
- **Worker ratio** is GIL-enabled median worker time / GIL-disabled median worker
  time. Both use the same native timer: launch through join and change publication,
  before the final undo checkpoint. It excludes preparation and final persistence.
- **Process ratio** uses those same two modes and includes launch, initialization,
  load, undo, save and shutdown. It excludes separate reopen verification and
  optional review rendering. Different-startup Main/stock runs never enter it.
- GIL-enabled workers can still overlap native operations that release the GIL.
  This comparison isolates the effect of removing the GIL; it does **not** measure
  fixed-work one-worker-versus-many-worker scaling or speedup over ordinary Main.
  `--jobs` changes both task count and total work, so sweeping it is not a
  strong-scaling curve. A separate fixed-work worker-count control is still needed.
- Schema v2 records and checks matching executable/manifest/fixture hashes,
  worker counts, observed GIL state and skipped startup before calculating ratios.
  Missing/duplicate repetitions, invalid times, or a mismatched contract suppress
  both ratios. The report renderer suppresses legacy schema-v1 ratios too.
- Results rotate execution order and exclude warm-up runs. Per-run values and
  ranges remain in `report.json`. Smoke profiles or fewer than three repetitions
  do not support reliable performance claims. A speedup below 1 means slower.
- Main dispatch counts, conflicts and available native socket counters help
  identify bottlenecks. They are not percentages of time waiting for Main.
- `--render` produces first-repeat review images outside the timers. Inspect
  these in the HTML report; images are not automatically declared visually correct.
- A task error, crash, timeout, missing result or scene mismatch fails the run.
  Logs and partial artifacts remain. The runner does not automatically retry an
  uncertain action. An optional stock-version mismatch is labeled separately
  from same-build worker parity; stock execution failures still fail the suite.

## Scope

This suite establishes useful-work timing and scoped scene correctness. It does
not certify unrestricted bpy thread safety, race freedom, interactive latency,
undo/redo, cancellation, Python callback safety, or sanitizer cleanliness. Keep
the existing native and GUI regression suites for those requirements. The suite
records failures for unsupported APIs instead of silently substituting a different
workload. Standard profiles should be run on an idle machine before making claims.

Runner checks (pytest needed only for these checks):

```bash
python3 -m pytest -q test_suite.py
```

## Earlier validation — September 10, 2026 (unmatched startup paths)

- Eight runner checks passed, including rejection of false speedups, missing
  repetitions, HTML escaping, and owned-process cleanup on timeout/interruption.
- All five smoke workloads passed with two jobs in both Mixar modes. Saved scene
  parity passed; all ten review images were inspected.
- Terrain, materials and shared-mesh smoke cases also passed with Blender 5.1.0
  as the optional stock baseline; its scene snapshots matched both Mixar modes.
- Standard/heavy profiles pass source admission checks but have not yet been
  performance-benchmarked. These smoke results are correctness evidence only.

Local results from this validation are under
`build/practical-parallel-evidence/smoke-20260910-side01/` and
`build/practical-parallel-evidence/stock-smoke-20260910-side01/` at the repo root.
The second run uses frozen helper sources and the owned-process cleanup path;
the initial rendering run predates those runner-only changes.
Those schema-v1 process ratios mix ordinary startup with isolated startup and
must not be used as parallelism speedup evidence. Their scene checks remain useful.


## Matched comparison validation — September 10, 2026

The 22 runner checks pass, including mismatched executable/fixture/manifest
contracts, wrong GIL state, missing/duplicate repetitions, non-finite timing,
legacy ratio suppression and identical CLI construction. All 20 smoke runs
(five cases across GIL-on, GIL-off, Main and stock Blender) pass with independent
saved-scene parity. Evidence: `build/practical-parallel-evidence/matched-smoke-20260910/`.
The app was cloned into a separate temporary bundle before these runs so the
ongoing development session could rebuild without changing the measured runtime.

The standard profile also passes all 60 runs: five workloads, ten jobs, three
measured repetitions plus one warm-up in each of GIL-on, GIL-off and Main.
Every measured saved scene matches the independently reopened Main reference;
the frozen executable stayed unchanged. Evidence:
`build/practical-parallel-evidence/matched-standard-20260910/report.html` and
`report.json`. Median GIL/no-GIL worker ratios were terrain 0.797, products
0.943, city 0.850 and materials 0.986 (below 1 means no-GIL was slower).
Shared mesh remains a correctness/contention case. These measurements establish
no throughput gain for the tested workloads; the machine was not certified idle,
so repeat on an idle machine before treating the ratios as stable performance.
No review renders or live GUI tests were run for this runner-only correction.
