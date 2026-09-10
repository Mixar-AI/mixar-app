# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Opt-in real-app checks: MIXAR_TEST_PARALLEL_APP=/absolute/path/to/Mixar.

Runs only the fixed diagnostic, with fresh process-local resource directories.
These tests cannot pass against bpy stubs and do not exercise the GUI.
"""

import json
import os
from pathlib import Path
import subprocess

import pytest


@pytest.fixture
def app(tmp_path):
    executable = os.environ.get("MIXAR_TEST_PARALLEL_APP")
    if not executable:
        pytest.skip("Set MIXAR_TEST_PARALLEL_APP to the built experimental app")
    executable = Path(executable).resolve(strict=True)
    environment = dict(os.environ, MIXAR_USER_RESOURCES=str(tmp_path / "resources"),
                       MIXAR_OPERATION_HISTORY_DIR=str(tmp_path / "history"))

    def run(name, arguments, expected_code=0):
        command = [str(executable), *arguments]
        with subprocess.Popen(command, env=environment, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as process:
            (tmp_path / f"{name}-ownership.json").write_text(json.dumps(
                {'pid': process.pid, 'command': command}, indent=2))
            try:
                stdout, stderr = process.communicate(timeout=90)
            except subprocess.TimeoutExpired:
                process.kill()
                stdout, stderr = process.communicate(timeout=10)
                (tmp_path / f"{name}.log").write_text(stdout + stderr)
                (tmp_path / f"{name}-WATCHDOG_FAILED.json").write_text(json.dumps(
                    {'pid': process.pid, 'watchdog_termination': True}))
                pytest.fail('Owned app exceeded watchdog; termination is failed cancellation')
            result = subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
        (tmp_path / f"{name}.log").write_text(result.stdout + result.stderr)
        assert result.returncode == expected_code, result.stdout + result.stderr
        return result

    return run


PREFIX = ["--background", "--factory-startup", "--disable-autoexec", "--",
          "--mixar-parallel-diagnostic"]


@pytest.mark.parametrize("case", ["extra", "relative", "unknown"])
def test_invalid_diagnostic_exits_before_initialization(app, tmp_path, case):
    output = tmp_path / "must-not-exist"
    args = [*PREFIX, "nogil", str(output)]
    if case == "extra":
        args += ["--python-expr", "raise AssertionError('must not execute')"]
    elif case == "relative":
        args[-1] = "relative-output"
    else:
        args[-2] = "invalid"
    result = app(case, args, expected_code=2)
    assert "Invalid isolated parallel diagnostic arguments" in result.stderr
    assert "bootstrap" not in result.stdout.lower()
    assert "crash" not in (result.stdout + result.stderr).lower()
    assert not output.exists()


def test_fixed_python_overlap_and_shared_scene_persistence(app, tmp_path):
    outputs = []
    for mode in ("gil", "nogil"):
        output = tmp_path / mode
        result = app(mode, [*PREFIX, mode, str(output)])
        assert "MIXAR_ISOLATED_PARALLEL_DIAGNOSTIC_PASSED" in result.stdout
        assert "MIXAR_SOURCE_HOST_PROBE_PASSED" in result.stdout
        assert "MIXAR_CANCELLATION_ADMISSION_PROBE_PASSED" in result.stdout
        assert "MIXAR_INTERNAL_CALLBACK_STOP_PROBE_PASSED" in result.stdout
        assert "MIXAR_RNA_LINK_ALIASES_INVALIDATED" in result.stdout
        assert "MIXAR_RNA_CONSTRUCTOR_ALIASES_INVALIDATED" in result.stdout
        receipt = json.loads((output / "result.json").read_text())
        host = json.loads((output / 'source-host/proof.json').read_text())
        assert host['gil_enabled'] is (mode == 'gil')
        assert all(host[key] for key in ('start_returned_with_live_workers',
            'foreign_thread_rejected', 'stale_handles_rejected', 'cached_native_finish',
            'single_persistence', 'constructor_failure_released_host',
            'original_main_exception_preserved', 'unfinished_host_left_for_exit'))
        assert host['cancel_partial_objects'] == host['exception_partial_objects'] == 10
        assert host['cancel_followed_by_exit']
        cancellation = host['cancellation_admission']
        assert cancellation['normal_cleanup_verified']
        assert len(cancellation['rejections']) == 14 and cancellation['subsequent_batch_success']
        assert len(cancellation['runs']) == 2
        assert all(row['cleanup_verified'] and row['ownership_released'] and
                   row['join_seconds_from_request'] < 6 for row in cancellation['runs'])
        main = host['main_access']
        assert main['reentrant_host_and_batch_start_rejected'] == ['host', 'batch']
        assert main['guarded_main_entries'] == 24 and main['dispatch_edits_preserved'] == 10
        assert main['frame_lifecycle_rejections'] == ['poll', 'cancel', 'finish', 'wait', 'nested']
        assert main['python_workers_progressed_inside_frame'] == 10
        assert main['frame_edits_preserved'] == [index * 2 + 0.25 for index in range(10)]
        assert main['frame_exception_released_ownership']
        assert main['idle_frame_admission_rejected']
        assert all(main[key] for key in ('dispatcher_grant_released_after_each_poll',
            'ready_unfinished_still_rejected', 'conversion_callback_not_invoked',
            'main_access_recovered_after_finish'))
        launch = json.loads((output / "launch-proof.json").read_text())
        jobs = json.loads((output / 'native-jobs-proof.json').read_text())
        assert jobs['native_jobs_verified'] and jobs['cases'] == 5
        assert jobs['gil_enabled'] is (mode == 'gil')
        prefetch = json.loads((output / 'prefetch-proof.json').read_text())
        assert prefetch['prefetch_verified'] and prefetch['rendered_frames_checked'] == 2
        assert prefetch['gil_enabled'] is (mode == 'gil')
        assert launch['launch_recovery_verified'] and launch['failed_after_launches'] == [0, 1, 3]
        assert launch['gil_enabled'] is (mode == 'gil')
        assert receipt["gil_enabled"] is (mode == "gil")
        assert receipt["exact_geometry"] and receipt["startup_scripts_skipped"]
        assert receipt["batch_undo_verified"]
        assert receipt["deferred_undo_cases_verified"] == 9
        assert receipt["frame_publication_cases_verified"] == 9
        assert receipt["window_start_cases_verified"] == 8
        assert receipt["simultaneously_detached"] == 10
        assert receipt["distinct_scripts"] == 10
        assert len({worker["filename"] for worker in receipt["workers"]}) == 10
        for index, worker in enumerate(receipt["workers"]):
            assert worker["stdout"] == f"TASK_BEGIN {index}\nTASK_END {index}\n"
        assert receipt["main_dispatch_executed"] > 120
        assert receipt["scheduler_cases_verified"] == 6
        assert receipt["shared_mesh"]["scheduler_cases_verified"] == 6
        assert receipt["window_loop_cases_verified"] == 15
        assert receipt["shared_mesh"]["window_loop_cases_verified"] == 15
        assert receipt["lifecycle_cases_verified"] == 6
        assert receipt["shared_mesh"]["lifecycle_cases_verified"] == 6
        assert receipt["exact_topology"] and receipt["total_faces"] == 39690
        assert all(worker["surface_from_worker"] for worker in receipt["workers"])
        assert all(worker["allocated_from_worker"] for worker in receipt["workers"])
        assert receipt["shared_mesh"]["whole_snapshots_verified"] == 400
        assert receipt["shared_mesh"]["simultaneously_detached"] == 10
        assert len({worker["native_thread_id"] for worker in receipt["workers"]}) == 10
        assert all(worker["worker_rna_lookup"] for worker in receipt["workers"])
        assert all(worker["task_context_verified"] for worker in receipt["workers"])
        assert all(worker["task_context_verified"] for worker in receipt["shared_mesh"]["workers"])
        assert all(worker["worker_rna_lookup"] for worker in receipt["shared_mesh"]["workers"])
        assert all(worker["main_context_verified"] for worker in receipt["workers"])
        assert all(worker["main_context_verified"] for worker in receipt["shared_mesh"]["workers"])
        assert receipt["object_transforms_verified"]
        assert receipt["shared_mesh"]["whole_object_properties_verified"]
        assert receipt["shared_mesh"]["main_dispatch_executed"] == 122
        assert receipt["shared_mesh"]["independent_vector_components_verified"]
        assert receipt["shared_mesh"]["independent_euler_components_verified"]
        assert receipt["shared_mesh"]["native_transform_accumulation_verified"]
        assert receipt["shared_mesh"]["live_matrix_ownership_verified"]
        assert all(worker["native_transform_verified"] for worker in receipt["workers"] + receipt["shared_mesh"]["workers"])
        assert all(worker["object_access_verified"] for worker in receipt["workers"])
        assert all(worker["vector_view_verified"] and worker["euler_view_verified"] and worker["local_matrix_verified"] and worker["escaped_vector_rejected"]
                   for worker in receipt["workers"])
        ratio = receipt["python_cpu_over_wall"]
        assert ratio <= 1.10 if mode == "gil" else ratio > 1.25
        outputs.append(str(output))
    verify = Path(__file__).with_name("parallel_isolated_reopen_probe.py")
    result = app("reopen", ["--background", "--factory-startup", "--disable-autoexec",
                            "--python-exit-code", "1", "--python", str(verify), "--",
                            str(tmp_path / "reopened"), *outputs])
    assert "MIXAR_ISOLATED_REOPEN_PROBE_PASSED" in result.stdout
