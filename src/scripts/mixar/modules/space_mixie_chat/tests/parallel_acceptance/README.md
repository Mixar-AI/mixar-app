# Shared-scene parallel Blender acceptance

This suite targets **multiple Python programs executing concurrently in one
Blender process against the same scene**. Separate app launches isolate test
cases and reopen results; they are never counted as parallel workers.

No finite suite covers every script or schedule. A pass applies to the selected
cases, frozen runtime, platform and parameters in the evidence. It does not
certify arbitrary `bpy`, collaborative transactions or production readiness.

## Run

Use a fresh virtual environment with this directory's `requirements.txt`, Xcode's
compiler on macOS (Clang elsewhere), and a **frozen copy** of the experimental
app. Do not test a bundle while another task is installing into it. GUI checks
use the separately checked-out `mixar-qa-harness`, an isolated profile and an
owned app; no paid agent request is sent. Keep the display awake for GUI runs.

From the repository root:

```sh
python -m pip install -r src/scripts/mixar/modules/space_mixie_chat/tests/parallel_acceptance/requirements.txt
python src/scripts/mixar/modules/space_mixie_chat/tests/parallel_acceptance/run.py \
  --app /absolute/path/to/frozen/Mixar.app \
  --harness /absolute/path/to/mixar-qa-harness \
  --free-threaded-python /absolute/path/to/python3.14t \
  --out /absolute/path/to/new-evidence-directory \
  --profile quick
```

The standalone free-threaded Python needs its development headers. The
experimental macOS bundle includes it at
`Contents/Resources/5.0/python/bin/python3.14t`.

Use `--profile full` for 1, 2, 4, 8, 16, 32 and 64 workers, three deterministic
input seeds, 128 contention steps, 50 successive GUI batches, and one warmup
plus three measured scaling/practical repetitions. Quick uses 1, 4 and 16
workers, one seed, 24 contention steps and three GUI batches. Both exercise the
64-task maximum and reject zero/65 tasks. Quick timings are diagnostic only.

`--groups stress cancellation scaling` selects a subset. Every report lists
omitted groups. `--group-timeout` defaults to 1800 seconds **per group**; raise
it deliberately for large full runs on slower machines. Each child still has
its own timeout. Output directories must not already exist.

Direct pytest execution supports `MIXAR_ACCEPTANCE_WORKERS`,
`MIXAR_ACCEPTANCE_SEEDS`, `MIXAR_ACCEPTANCE_STEPS`,
`MIXAR_ACCEPTANCE_SOAK_BATCHES`, `MIXAR_ACCEPTANCE_GRID`,
`MIXAR_ACCEPTANCE_REPEATS` and `MIXAR_ACCEPTANCE_WARMUPS`. The runner chooses these
from its profile. GUI service-gap and RSS-growth budgets default to 5 seconds
and 256 MiB, configurable with `MIXAR_ACCEPTANCE_MAIN_GAP_LIMIT` and
`MIXAR_ACCEPTANCE_RSS_GROWTH_MB`. These loose stall/leak tripwires are not a
frame-rate or memory-efficiency claim; raw samples are retained.

## Coverage and independent evidence

The entry point combines new adversarial tests with the existing runtime tests;
the existing tests are not duplicated into a second implementation.

| Group | Scenarios and assertions |
|---|---|
| `harness` | Skipped/missing tests cannot pass the gate; nonzero exits, collection failures, watchdog kills and overwritten evidence are rejected. Generated scripts are admitted and fixed work is partitioned exactly once. Includes benchmark comparison regressions. |
| `policy` | Whole-batch admission before effects, declaration/source limits, protected capabilities, cancellation interception/cleanup restrictions, build isolation. These are policy tests, not native race proof. |
| `native` | Actual C++ ownership coordinator: overlapping independent writers/readers, shared reader/writer exclusion, reverse resource ordering, lifecycle drain, epochs, retirement, handles, bindings, cancellation waits and batch exclusion. |
| `python-native` | Actual C++ dispatcher/output/weakref extensions using the free-threaded Python ABI, plus the ordinary weakref control. |
| `transport` | Concurrent duplicate requests, idempotency keys, queue limits, acknowledgement handling, disconnect/session isolation and deferred Main callbacks. In-memory protocol tests; real app dispatch is additionally covered in `gui`. |
| `app` | Real GIL/no-GIL execution and CPU overlap, Main handoff/frame/lifecycle probes, stale handles, linked-data restrictions, existing-scene edits, copies, vertex views, materials, nodes/sockets/links, retirement, partial failures and independent reopen/render checks. |
| `stress` | Seeded edits on private meshes plus deliberately shared linked mesh/material; independent worker globals/active object/selection, exact final coordinates, atomic material snapshots, isolated stdout/results, maximum 64-task batch, one worker failing after mutation, invalid batch size with no prefix execution, 64-root per-task creation capacity. Runs both GIL modes. |
| `cancellation` | Broad/specific/bare catches and looping `finally` must be refused before any prefix runs or terminate with attributed deadline failure. Bounded cleanup executes exactly once; partial scene remains readable. A forced watchdog kill fails the test. Both GIL modes. |
| `soak` | Repeated batches in the same owned process; native undo/redo after each batch; accumulated shared-state oracle; pending/running cancellation followed by another successful batch; Main timer service gaps/RSS; save/reopen. |
| `gui` | Existing live parallelism, user edit/undo, shader pixel parity, RNA constructor rejection, real RPC dispatcher and cancellation lifecycle scenarios. |
| `practical` | Terrain generation, product variants, city buildings, material authoring and linked-mesh contention. Identical workload/fixture/runtime in GIL and no-GIL modes, with ordinary Main execution as an independent result reference. Every measured saved scene must match. |
| `scaling` | The same 64 terrain tiles distributed over 1–64 no-GIL workers, starting from identical pre-created empty objects. Full coordinate/topology hashes and analytic height checks after independent reopen; rotated run order; worker time, total process time, conflict count, Main calls, speedup and efficiency recorded. |
| `sanitizers` | Real ownership, retirement, handle and node components compiled separately with ASan+UBSan and TSan. Instrumentation errors fail. These are **not full-app sanitizer runs**. |

The shared-mesh oracle deliberately uses exactly representable dyadic
translations, so every legal ordering has the same exact final coordinates.
It tests native-operation exclusion without assuming a whole Python script or
`read; modify; write` expression is a transaction. Whole material reads may see
any complete writer value. Worker selection overrides must not replace the
Main user's selection. GUI undo follows Blender's chronological global history;
the suite does not invent a per-agent undo contract.

External source admission currently offers no `array` import/buffer constructor.
The seeded external-source test therefore uses admitted indexed reads and a
full native reopen oracle; internal diagnostic bulk-buffer coverage is a
separate path. Do not add imports to production merely to make a fixture pass.

The current creation budget is 64 roots per task: each new mesh/object pair uses
two. The scaling fixture pre-creates its 64 empty meshes/objects so the one-worker
control does not exceed that budget. Every count times the same computation,
mesh population and transforms. Creation throughput remains in the practical
workloads, and the root-capacity boundary has its own explicit test.

## Read the results

`report.json` and `report.md` distinguish passed, failed, incomplete and omitted
groups. Each group retains JUnit cases, command/log/process outcomes and fresh
case folders. New black-box tests retain input manifests, terminal receipts and
saved `.blend` files. Test/helper sources are copied into `source/`; hashes detect
an executable, selected test/helper or installed parallel runtime module changing
during a run. Preserve the frozen app with the evidence
when reproducing a failure; a hash does not preserve the file itself.

`scaling.json` records identical-work scaling separately from the practical
benchmark's matched GIL/no-GIL comparison. Geometry mismatch, failure, missing
samples or invalid controls must never produce a performance claim. Correct
output with slowdown is still a correctness pass. Even the full profile needs
controlled idle hardware before its timings support a performance claim.

Inspect the GUI PNGs and existing renderer outputs yourself. Numeric success
does not prove the viewport is correct. The soak rejects blank framebuffers,
retaining up to three read-only capture attempts; it never replays scene edits
to obtain a screenshot. Its fixture also waits for actual owned-process exit,
not just the QA socket closing. A screenshot while idle does not prove
Main remains serviceable during workers; the existing live scenario asserts
workers are running on both sides of the capture, while the soak logs timer gaps.

Watchdogs only terminate owned child sessions and always fail the affected
case. The outer runner first interrupts pytest to let fixtures unwind. The GUI
launcher verifies PID and instance identity before quitting; it refuses to kill
an unresponsive app or a different instance. If cleanup cannot complete, its
ownership record and logs remain for investigation. Never call that successful
cancellation or automatically replay an uncertain batch.

## Boundaries still requiring tests as capabilities grow

- Full Blender ASan/UBSan/TSan builds, schedule perturbation across many seeds,
  and forced allocation/serialization/publication failures at every native
  ownership transition.
- Windows/Linux GUI adapters and ABI/build matrices; results on one Mac do not
  establish platform parity.
- Long native operations that cannot cooperate with cancellation, repeated
  quit/file replacement during every worker phase, crash recovery and disk-full
  save/reopen failure. Existing targeted lifecycle probes are not exhaustive
  fault injection.
- Edit/sculpt/paint modes, modifiers, depsgraph evaluation, physics, animation,
  render/GPU operations and add-on callbacks as each becomes worker-accessible.
- True multi-client editing: stale scene versions, semantic conflicts,
  authorization, user presence and selective per-agent undo. Execution-context
  separation is not collaboration isolation.
- Hours-long mixed-workload soak and bounded memory after caches and global
  undo history reach steady state. Fifty small batches is an initial regression
  gate, not endurance certification.

For every newly admitted API, add: independent owners, the same owner, linked
aliases, Main/worker overlap, invalid/stale arguments, failure/cancellation after
mutation, cleanup and next-batch recovery, undo/reopen, and a practical workload.
Use a native overlap assertion where parallelism is claimed; elapsed time alone
and ten started thread IDs cannot prove simultaneous execution. Keep unsupported
behavior explicit until its implementation and tests exist.
