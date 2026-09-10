/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "../BPY_parallel_diagnostic.hh"
#include "../BPY_extern_run.hh"
#include "BLI_mixar_parallel_diagnostic.hh"

#include "BKE_global.hh"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

namespace {
using blender::mixar::parallel::DiagnosticMode;
DiagnosticMode mode = DiagnosticMode::Disabled;
std::string output;
std::string input;
bool gui_no_gil = false;
bool gui_gil_control = false;

constexpr const char *launch_program = R"PY(
import bpy, _bpy, importlib.util, json, sys
from pathlib import Path
path = Path(bpy.utils.resource_path('LOCAL')) / 'scripts/mixar/modules/space_mixie_chat/core/parallel_source_batch.py'
spec = importlib.util.spec_from_file_location('_mixar_launch_recovery_controller', path)
controller = importlib.util.module_from_spec(spec)
spec.loader.exec_module(controller)
output = Path(_bpy._mixar_parallel_diagnostic_output)
expected_gil = not _bpy._mixar_parallel_diagnostic_no_gil
def save_failure(batch, count):
    destination = output / ('launch-failure-' + str(count))
    destination.mkdir(exist_ok=False)
    try:
        controller._save_batch(batch, destination, expected_gil, None, True, 100000,
                               scope='native_launch_fault_probe_shared_scene')
    except RuntimeError as error:
        assert str(error) == 'Parallel batch launch failed; results and scene were saved', error
    else:
        raise AssertionError('Launch failure was reported as success')
    receipt = json.loads((destination / 'result.json').read_text())
    assert receipt['launch_error']['type'] == 'RuntimeError'
    assert sum(row['launched'] for row in receipt['tasks']) == count
    assert receipt['undo_recorded'] and receipt['undo_error'] is None
    assert (destination / 'parallel-scripts.blend').is_file()
    return True
assert _bpy._mixar_task_launch_probe(save_failure)
assert _bpy._mixar_task_jobs_probe(bpy.data.objects['ParallelPython0'].data)
(output / 'native-jobs-proof.json').write_text(json.dumps({'native_jobs_verified': True, 'cases': 5, 'gil_enabled': expected_gil}) + '\n')
assert _bpy._mixar_task_prefetch_probe()
(output / 'prefetch-proof.json').write_text(json.dumps({'prefetch_verified': True, 'rendered_frames_checked': 2, 'gil_enabled': expected_gil}) + '\n')
assert sys._is_gil_enabled() == expected_gil
(output / 'launch-proof.json').write_text(json.dumps({'launch_recovery_verified': True,
    'gil_enabled': expected_gil, 'failed_after_launches': [0, 1, 3]}) + '\n')
)PY";

/* Installed controller admits external source before any worker is launched. */
constexpr const char *source_program = R"PY(
import bpy, _bpy, importlib.util
from pathlib import Path
path = Path(bpy.utils.resource_path('LOCAL')) / 'scripts/mixar/modules/space_mixie_chat/core/parallel_source_batch.py'
spec = importlib.util.spec_from_file_location('_mixar_parallel_source_batch', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.run(_bpy._mixar_parallel_source_input, _bpy._mixar_parallel_diagnostic_output)
)PY";

/* Runs only after WM initialization. Startup scripts and extensions are skipped
 * in this mode. The worker program is fixed in the native transfer diagnostic.
 */
constexpr const char *program = R"PY(
import _bpy, bpy, sys, json, os
from array import array
from pathlib import Path
from math import sin, pi
assert bpy.app.background
assert 'mathutils' in sys.modules
assert sys.modules['mathutils'].Vector.__flags__ & (1 << 12)
assert 'bootstrap' not in sys.modules
assert not any(name.startswith('mixar.bootstrap.') for name in sys.modules)
expected_gil = not _bpy._mixar_parallel_diagnostic_no_gil
assert sys._is_gil_enabled() == expected_gil
output = Path(_bpy._mixar_parallel_diagnostic_output)
output.mkdir(parents=True, exist_ok=False)
for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
meshes = []
for index in range(10):
    mesh = bpy.data.meshes.new('__mixar_transfer_probe_' + str(index))
    obj = bpy.data.objects.new('ParallelPython' + str(index), mesh)
    bpy.context.scene.collection.objects.link(obj)
    meshes.append(mesh)
result = _bpy._mixar_python_mesh_transfer_probe(meshes)
assert all(row['allocated_from_worker'] for row in result['workers'])
assert result['main_dispatch_executed'] > 120
assert all(row['surface_from_worker'] for row in result['workers'])
assert result['simultaneously_detached'] == 10
assert len({row['native_thread_id'] for row in result['workers']}) == 10
def expected_transform(index):
    return ((index * 0.02, index * 0.01, index * 0.06),
            (0, 0, index * 0.01), (0.92 + index * 0.01, 0.96 + index * 0.005, 1))
assert all(row['object_access_verified'] and row['vector_view_verified'] and row['euler_view_verified'] and row['local_matrix_verified'] and row['escaped_vector_rejected'] for row in result['workers'])
for index in range(10):
    obj = bpy.data.objects['ParallelPython' + str(index)]
    assert obj.rotation_mode == ('XYZ', 'XZY', 'YXZ', 'YZX', 'ZXY', 'ZYX')[index % 6]
    for name, expected in zip(('location', 'rotation_euler', 'scale'), expected_transform(index)):
        assert array('f', getattr(obj, name)) == array('f', expected)
for index, (mesh, row) in enumerate(zip(meshes, result['workers'])):
    values = array('f', [0]) * (len(mesh.vertices) * 3)
    mesh.vertices.foreach_get('co', values)
    expected = array('f', (v for y in range(64) for x in range(64) for v in
                          (index % 5 * 3 + x / 63 * 2,
                           index // 5 * 3 + y / 63 * 2,
                           sin(pi * x / 63) * sin(pi * y / 63) * (0.35 + index * 0.03))))
    expected[0] += 0.005
    assert values == expected
    assert len(mesh.polygons) == 3969 and len(mesh.loops) == 15876
    assert len(mesh.edges) == 8064
    indices = array('i', [0]) * len(mesh.loops)
    mesh.loops.foreach_get('vertex_index', indices)
    assert indices == array('i', (v for y in range(63) for x in range(63) for v in
                                 (y * 64 + x, y * 64 + x + 1,
                                  (y + 1) * 64 + x + 1, (y + 1) * 64 + x)))
    checksum = index + 1
    for step in range(row['python_iterations']):
        checksum = (checksum * 1664525 + 1013904223 + step) & 0xffffffff
    assert checksum == row['python_checksum']
assert sys._is_gil_enabled() == expected_gil
cpu = sum(row['python_cpu_seconds'] for row in result['workers'])
ratio = cpu / result['worker_wall_seconds']
result.update(gil_enabled=sys._is_gil_enabled(), python_cpu_seconds=cpu,
              python_cpu_over_wall=ratio, pid=os.getpid(), exact_geometry=True,
              startup_scripts_skipped=True, exact_topology=True,
              total_faces=39690)
shared = _bpy._mixar_python_mesh_transfer_probe([meshes[0]] * 10)
assert sum(row['whole_snapshots'] for row in shared['workers']) == 400
assert shared['main_dispatch_executed'] == 122
assert all(row['main_context_verified'] for row in result['workers'] + shared['workers'])
assert all(row['object_access_verified'] for row in shared['workers'])
assert all(row['native_transform_verified'] for row in result['workers'] + shared['workers'])
obj = bpy.data.objects['ParallelPython0']
for component, name in enumerate(('location', 'rotation_euler', 'scale')):
    actual = array('f', getattr(obj, name))
    if name == 'location':
        assert actual == array('f', (101, 102, 103))
    elif name == 'rotation_euler':
        assert actual == array('f', (0.125, 0.25, 0.375))
    else:
        assert any(actual == array('f', expected_transform(index)[component]) for index in range(10))
    setattr(obj, name, expected_transform(0)[component])
result['object_transforms_verified'] = True
shared['whole_object_properties_verified'] = True
shared['independent_vector_components_verified'] = True
shared['independent_euler_components_verified'] = True
values = array('f', [0]) * (len(meshes[0].vertices) * 3)
meshes[0].vertices.foreach_get('co', values)
base = values[1]
assert 1 <= base <= 10
assert all(value == base + (1.25 if i % 3 == 0 else 0) for i, value in enumerate(values))
shared['native_transform_accumulation_verified'] = True
assert all(row['live_matrix_ownership_verified'] for row in shared['workers'])
shared['live_matrix_ownership_verified'] = True
shared['conflicts'] = sum(row['conflicts'] for row in shared['workers'])
shared['whole_snapshots_verified'] = 400
result['shared_mesh'] = shared
# Restore the independent reference geometry for the persistence comparison.
values = array('f', (v for y in range(64) for x in range(64) for v in
                    (x / 63 * 2, y / 63 * 2,
                     sin(pi * x / 63) * sin(pi * y / 63) * 0.35)))
values[0] += 0.005
meshes[0].vertices.foreach_set('co', values)
assert sys._is_gil_enabled() == expected_gil
# Preserve evidence even if a performance assertion fails on this host.
(output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
if expected_gil:
    assert ratio <= 1.10, result
else:
    assert ratio > 1.25, result
result['batch_undo_verified'] = _bpy._mixar_task_undo_probe()
assert result['batch_undo_verified']
result['deferred_undo_cases_verified'] = _bpy._mixar_task_undo_transition_probe()
assert result['deferred_undo_cases_verified'] == 9
result['frame_publication_cases_verified'] = _bpy._mixar_task_frame_publication_probe()
assert result['frame_publication_cases_verified'] == 9
result['window_start_cases_verified'] = _bpy._mixar_task_window_start_probe()
assert result['window_start_cases_verified'] == 8
assert sys._is_gil_enabled() == expected_gil
(output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
bpy.context.view_layer.update()
bpy.ops.wm.save_as_mainfile(filepath=str(output / 'parallel-python-diagnostic.blend'))
print('MIXAR_ISOLATED_PARALLEL_DIAGNOSTIC_PASSED', json.dumps(result))
)PY";
} // namespace

bool BPY_parallel_diagnostic_configure(int argc, const char **argv) {
  const char *gui = std::getenv("MIXAR_PARALLEL_GUI_NO_GIL");
  if (gui && *gui && std::strcmp(gui, "0") && std::strcmp(gui, "1")) {
    std::fputs("MIXAR_PARALLEL_GUI_NO_GIL must be 0 or 1\n", stderr);
    return false;
  }
  gui_no_gil = gui && std::strcmp(gui, "1") == 0;
  const char *control = std::getenv("MIXAR_PARALLEL_GUI_GIL_CONTROL");
  if (control && *control && std::strcmp(control, "0") && std::strcmp(control, "1")) {
    std::fputs("MIXAR_PARALLEL_GUI_GIL_CONTROL must be 0 or 1\n", stderr);
    return false;
  }
  gui_gil_control = control && std::strcmp(control, "1") == 0;
  if (gui_gil_control && !gui_no_gil) {
    std::fputs("GIL control requires the opted-in parallel GUI runtime\n", stderr);
    return false;
  }
  mode = blender::mixar::parallel::diagnostic_mode(argc, argv);
  if (mode == DiagnosticMode::Invalid) {
    std::fputs("Invalid isolated parallel diagnostic arguments; no user "
               "scripts or extra options are allowed\n",
               stderr);
    return false;
  }
  if (mode != DiagnosticMode::Disabled) {
    output = argv[BPY_parallel_source_active() ? 8 : 7];
    if (BPY_parallel_source_active()) {
      input = argv[7];
    }
  }
  return true;
}
bool BPY_parallel_diagnostic_active() {
  return mode != DiagnosticMode::Disabled;
}
bool BPY_parallel_source_active() {
  return mode == DiagnosticMode::SourceGil ||
         mode == DiagnosticMode::SourceNoGil;
}
bool BPY_parallel_diagnostic_no_gil() {
  return mode == DiagnosticMode::NoGil || mode == DiagnosticMode::SourceNoGil;
}
bool BPY_parallel_gui_no_gil() {
  return mode == DiagnosticMode::Disabled && !G.background && gui_no_gil;
}
bool BPY_parallel_gui_gil_control() {
  return BPY_parallel_gui_no_gil() && gui_gil_control;
}
const char *BPY_parallel_diagnostic_output() { return output.c_str(); }
const char *BPY_parallel_source_input() { return input.c_str(); }
int BPY_parallel_diagnostic_run(bContext *C) {
  if (BPY_parallel_source_active()) {
    return BPY_run_string_exec(C, nullptr, source_program) ? 0 : 1;
  }
  return BPY_run_string_exec(C, nullptr, program) &&
                 BPY_run_string_exec(C, nullptr, launch_program) &&
                 BPY_parallel_source_host_probe(C)
             ? 0
             : 1;
}
