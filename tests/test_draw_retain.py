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
    assert counts == {"reused": 1, "verified": 2, "mismatches": 1, "full": 4}


def test_scenario_and_exact_comparison(tmp_path, monkeypatch):
    import runpy
    import struct
    import sys
    from types import SimpleNamespace
    import zlib

    scenario = runpy.run_path(str(ROOT / "tests/qa/draw_retain_e2e.py"))
    cases = scenario["CASES"]
    assert len({name for name, _, _ in cases}) == len(cases) >= 55
    for name, change, reset in cases:
        compile(change, name, "exec")
        compile(reset, name, "exec")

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
