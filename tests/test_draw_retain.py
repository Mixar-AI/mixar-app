# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compile the actual retention policy, including generation and verifier checks."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
B = ROOT / "src/source/blender"


def test_draw_retain(tmp_path):
    compiler = shutil.which("cl") or shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("requires a C++20 compiler")
    source = ROOT / "tests/native/draw_retain.cc"
    # Exercise the shipping CPU loop with instrumented batch and upload calls.
    body = (B / "draw/intern/draw_command.cc").read_text()
    start = body.index("  const bool reuse_parameters =", body.index("void DrawMultiBuf::generate_commands"))
    stop = body.index("  /* Allocate enough for the expansion pass.", start)
    (tmp_path / "prepare_groups.inc").write_text(body[start:stop])
    buffers = (B / "draw/intern/draw_command.hh").read_text().split("class DrawMultiBuf {")[1]
    for function in ("void clear()", "void append_draw("):
        assert "parameters_ready_ = false;" in buffers.split(function)[1].split("\n  }")[0]
    binary = tmp_path / "retain.exe"
    if Path(compiler).stem.lower() == "cl":
        args = ["/nologo", "/EHsc", "/std:c++20", f"/I{B / 'blenlib'}", f"/I{tmp_path}", str(source), f"/Fe:{binary}"]
    else:
        args = ["-std=c++20", "-pthread", "-I", str(B / "blenlib"), "-I", str(tmp_path), str(source), "-o", str(binary)]
    subprocess.run([compiler, *args], check=True, cwd=tmp_path)
    counts = json.loads(subprocess.check_output([binary], cwd=tmp_path))
    reasons = counts.pop("refused")
    assert {key: n for key, n in reasons.items() if n} == {"cold": 1, "batch": 1}
    assert counts == {"reused": 1, "verified": 2, "mismatches": 1, "full": 4, "gpu_subdiv_hits": 1}


def test_scenario_and_exact_comparison(tmp_path, monkeypatch):
    import runpy
    import struct
    import sys
    from types import SimpleNamespace
    import zlib

    monkeypatch.syspath_prepend(str(ROOT / "tests/qa"))
    scenario = runpy.run_path(str(ROOT / "tests/qa/draw_retain_e2e.py"))
    cases = scenario["CASES"]
    assert len({name for name, _, _ in cases}) == len(cases) >= 55
    for name, change, reset in cases:
        compile(change, name, "exec")
        compile(reset, name, "exec")
    labels = set()
    for setup, changes, reset in scenario["REUSE_CASES"]:
        compile(setup, "fixture", "exec")
        compile(reset, "reset", "exec")
        for index, (label, change, gpu) in enumerate(changes):
            assert label not in labels and bool(change) == bool(index)
            assert gpu or label not in {"cpu-read", "gpu-on", "subdivision-level", "shrinkwrap-target"}
            labels.add(label)
            compile(change, label, "exec")
    assert {"solidify", "solidify-hidden", "gpu-subdivision", "subdivision-before-wrap",
            "gpu-off", "gpu-on", "subdivision-level", "shrinkwrap-target", "cpu-read",
            "constraint-target", "random-rename", "vertex-edit", "matcap-replace", "matcap-flip",
            "cavity-factor"} <= labels

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    def png(red, label):
        header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
        data = zlib.compress(bytes([0, red, 100, 100]))
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"tEXt", b"name\0"+label)
                + chunk(b"IDAT", data[:3]) + chunk(b"IDAT", data[3:]) + chunk(b"IEND", b""))

    a, b = tmp_path / "a.png", tmp_path / "b.png"
    read = scenario["png_rows"]
    a.write_bytes(png(128, b"left"))
    b.write_bytes(png(128, b"right"))
    assert read(a) == read(b)
    b.write_bytes(png(129, b"left"))
    assert read(a) != read(b)
    b.write_bytes(b.read_bytes()[:-1] + b"\0")
    with pytest.raises(AssertionError):
        read(b)

    # Compile every emitted QA command including interpolated undo and reload scripts.
    monkeypatch.setitem(sys.modules, "lib", SimpleNamespace(ensure_scenes_drawer=lambda qa: None))
    monkeypatch.setenv("QA_SCENARIO_OUT", str(tmp_path))

    def command(kind, code, **options):
        assert kind == "eval"
        compile(code, "qa child", "exec")
        return {"mismatches": 0, "verified": 0, "reused": 0}

    scenario["run"].__globals__["png_rows"] = lambda path: path.name.startswith("filter-")
    scenario["run"](SimpleNamespace(cmd=command))


def test_draw_gates_and_invalidation():
    draw = B / "draw/intern"
    policy = (draw / "mixar_draw_retain.inc").read_text()
    admission = policy.split("static bool supported(")[1].split("static void capture_geometry")[0]
    assert "ob.modifiers.is_empty()" not in admission and "ob.constraints.is_empty()" not in admission
    for gate in ("eModifierType_Fluid", "eModifierType_ParticleSystem", "eModifierType_Hook",
                 "ob.particlesystem", "OB_DUPLI", "ME_WRAPPER_TYPE_SUBD", "ID_TAG_NO_MAIN",
                 "ob.runtime->data_eval == &mesh->id", "subdiv_ccg", "edit_mesh"):
        assert gate in admission
    assert "ref.is_dupli()" in policy
    context = (draw / "draw_context.cc").read_text()
    assert context.index("draw_retain::Reason::Instance") < context.index("object_duplilist(draw_ctx.")
    for mode in ("V3D_LIGHTING_MATCAP", "V3D_SHADING_VERTEX_COLOR", "V3D_SHADING_RANDOM_COLOR",
                 "U.gpu_flag", "IMB_colormanagement_working_space_get"):
        assert mode in policy
    assert "V3D_SHADING_TEXTURE_COLOR" not in policy
    passes = (B / "draw/engines/workbench/workbench_mesh_passes.cc").read_text()
    assert passes.count("bind_texture(WB_MATCAP_SLOT, &resources.matcap_tx)") == 2
    relations = (B / "draw/engines/overlay/overlay_relation.hh").read_text()
    assert "out->relations.add(target)" in relations
    setters = (B / "makesrna/intern/rna_access.cc").read_text()
    boolean = setters.split("void RNA_property_boolean_set(")[1].split("\n}")[0]
    assert '"show_expanded"' in boolean and "++draw_retain::mutation" in boolean
    assert "cache->resolution == sub->resolution" in policy
    assert "geometry.add(cache->patch_coords)" in policy
    discard = (draw / "draw_cache_impl_mesh.cc").read_text().split(
        "static void discard_buffers(")[1].split("\n}")[0]
    assert discard.index("++draw_retain::batch") < discard.index("GPU_BATCH_DISCARD_SAFE")
    assert "for (gpu::Batch *batch : cache.surface_per_mat)" in discard
    assert "cache.surface_per_mat.first()" not in discard
    wrapper = (B / "blenkernel/intern/mesh_wrapper.cc").read_text().split(
        "Mesh *BKE_mesh_wrapper_ensure_subdivision(Mesh *mesh)")[1]
    assert wrapper.rindex("if (mesh->runtime->wrapper_type") < wrapper.index(
        "++draw_retain::batch") < wrapper.index("mesh_wrapper_ensure_subdivision(mesh)")
    runtime = (B / "blenkernel/intern/mesh_runtime.cc").read_text()
    assert runtime.index("++draw_retain::batch") < runtime.index("BKE_id_free(")
    cache = (draw / "draw_cache_impl_mesh_cache.inc").read_text().split(
        "static void mesh_batch_cache_clear(")[1]
    assert cache.index("++draw_retain::batch") < cache.index("mesh_buffer_cache_clear(mbc)")
    assert cache.index("++draw_retain::batch") < cache.index("mesh_batch_cache_free_subdiv_cache")
    generation = (draw / "draw_cache_impl_mesh_batches.inc").read_text()
    assert generation.index("batch_requested & ~cache.batch_ready") < generation.rindex(
        "++draw_retain::batch") < generation.index("const bool do_subdivision")
    creation = (draw / "draw_cache_impl_mesh_create.inc").read_text()
    assert "DRW_create_subdivision(" in creation and "mesh_batch_cache_free_subdiv_cache" in creation


def test_descriptor_pool_lifecycle(tmp_path):
    compiler = shutil.which("cl") or shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("requires a C++20 compiler")
    directory = B / "gpu/vulkan"
    sources = [(directory / f"vk_descriptor_pools.{ext}").read_text() for ext in ("hh", "cc")]
    methods = "\n".join(s[s.index("namespace blender::gpu {"):] for s in sources)
    (tmp_path / "descriptor_methods.inc").write_text(methods)
    source = ROOT / "tests/native/descriptor_pools.cc"
    binary = tmp_path / "pools.exe"
    if Path(compiler).stem.lower() == "cl":
        args = ["/nologo", "/EHsc", "/std:c++20", f"/I{tmp_path}", str(source), f"/Fe:{binary}"]
    else:
        args = ["-std=c++20", "-pthread", "-I", str(tmp_path), str(source), "-o", str(binary)]
    subprocess.run([compiler, *args], check=True, cwd=tmp_path)
    subprocess.run([str(binary)], check=True, cwd=tmp_path)


def test_redraw_memory_replay(monkeypatch):
    import runpy
    import sys
    from types import SimpleNamespace

    scenario = runpy.run_path(str(ROOT / "tests/qa/redraw_memory_e2e.py"))
    run = scenario["run"]
    monkeypatch.setitem(sys.modules, "lib", SimpleNamespace(ensure_scenes_drawer=lambda qa: None))
    commands = []

    def command(kind, code, **kwargs):
        assert kind == "eval" and "mixar_draw_retain_stats" not in code
        compile(code, "redraw", "exec")
        commands.append(code)
        return [42, [1, 0, 0, 0]] if len(commands) == 1 else 42

    run.__globals__["sample"] = lambda pid: {"rss": 100}
    assert run(SimpleNamespace(cmd=command))["frames"] == 1500
    assert len(commands) == 32 and "tag_redraw" in commands[-1]
    for index, code in enumerate(commands[1:-1]):
        assert f"first, count, initial = {index*50+1}, 50," in code
    for key, rate in (("rss", .5), ("private", .5), ("maps", 2)):
        rows = [{"frame": f, key: min(f, 300) + 500 * (f >= 900)} for f in range(0, 1501, 50)]
        scenario["check"](rows)
        for row in rows:
            row[key] = row["frame"] * rate
        with pytest.raises(AssertionError, match=key):
            scenario["check"](rows)


def test_redraw_memory_platform_units(tmp_path, monkeypatch):
    import ctypes
    import runpy
    import sys
    from unittest.mock import Mock

    sample = runpy.run_path(str(ROOT / "tests/qa/redraw_memory_e2e.py"))["sample"]
    root = tmp_path / "123"
    root.mkdir()
    (root / "status").write_text("VmPeak: 7777 kB\nVmRSS:\t2048 kB\n")
    (root / "maps").write_bytes(b"a\nb\nc\n")
    monkeypatch.setitem(sample.__globals__, "Path", lambda path: tmp_path)
    monkeypatch.setattr(sys, "platform", "linux")
    assert sample(123) == {"rss": 2, "maps": 3}

    monkeypatch.setattr(sys, "platform", "darwin")
    ps = Mock(return_value=b"  4096\n")
    monkeypatch.setattr(subprocess, "check_output", ps)
    assert sample(123) == {"rss": 4}
    ps.assert_called_once_with(["ps", "-o", "rss=", "-p", "123"])

    def read(handle, data, size):
        counters = data._obj
        assert handle == 100 and size == counters.cb == ctypes.sizeof(counters)
        counters.WorkingSetSize = 5 << 20
        counters.PrivateUsage = 6 << 20
        return True

    kernel, api = Mock(), Mock()
    kernel.OpenProcess.return_value = 100
    api.GetProcessMemoryInfo.side_effect = read
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", Mock(side_effect=[kernel, api]), raising=False)
    assert sample(123) == {"rss": 5, "private": 6}
    kernel.CloseHandle.assert_called_once_with(100)
