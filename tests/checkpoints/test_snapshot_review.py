# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reviewer reproductions run in isolation so their mocks cannot leak."""
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

HERE = Path(__file__).resolve().parent
B = HERE.parents[1] / "src/source/blender"
WM = B / "windowmanager/intern"


@pytest.fixture(scope="module")
def native(tmp_path_factory):
    def run(name):
        compiler = shutil.which("c++")
        if sys.platform == "win32" or not compiler:
            pytest.skip("requires standalone c++")
        temp = tmp_path_factory.mktemp(name)
        subprocess.run([sys.executable, HERE / f"review_{name}.py"], cwd=temp, check=True)
        subprocess.run([compiler, "-std=c++20", "-pthread", f"check_{name}.cc",
                        "-I", B / "blenloader/intern", "-o", "check"], cwd=temp, check=True)
        return subprocess.check_output([temp / "check"], cwd=temp, text=True, timeout=30)
    from functools import lru_cache
    return lru_cache(None)(run)


def test_two_gib(native):
    assert "parallel=1 bytes=2147483680 expected=2147483680 critical_error=0" in native("large")


@pytest.mark.parametrize("case", ["edit", "diskfull"])
def test_journal(tmp_path, case):
    subprocess.run([sys.executable, HERE / "review_recovery.py", case], cwd=tmp_path, check=True)


def test_slow_timer(native):
    assert "attempts=0 fallback=0" not in native("timer")


def test_later_job(native):
    assert "file=1 poll=1" in native("timer")


def test_turn_save_callbacks():
    code = (WM / "wm_snapshot_jobs.hh").read_text().split("static int start(")[1]
    post = code.index("BKE_CB_EVT_SAVE_POST)")
    assert code.index("BKE_CB_EVT_SAVE_PRE") < code.index("BLO_snapshot_capture") < post
    assert code.index("if (!captured)") < code.index("std::thread([") < post
    assert "BKE_CB_EVT_SAVE_POST_FAIL" in code


def test_turn_skips_live_image_flush():
    code = (WM / "wm_snapshot_jobs.hh").read_text().split("static int start(")[1]
    assert "ED_image_internal_autosave_flush" not in code
    assert "if (!turn)" in code.split("BLO_snapshot_capture")[0]


@pytest.mark.parametrize("failure", ["copy", "sync", "replace", "permission", "ok"])
def test_cross_volume_transfer_preserves_source_until_durable(tmp_path, monkeypatch, failure):
    import errno
    from mixar.modules.session_recovery import journal

    src, dst = tmp_path / "native", tmp_path / "sp-1.mixar"
    src.write_bytes(b"complete")
    real = journal.replace

    def rename(a, b):
        if a == src:
            if failure == "permission":
                raise PermissionError
            raise OSError(errno.EXDEV, "cross device")
        if failure == "replace":
            raise PermissionError
        real(a, b)

    def error(*_):
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(journal, "replace", rename)
    if failure == "copy":
        monkeypatch.setattr(journal.shutil, "copyfileobj", error)
    elif failure == "sync":
        monkeypatch.setattr(journal.os, "fsync", error)
    if failure in ("ok", "permission"):
        journal.move_file(src, dst)
        assert dst.read_bytes() == b"complete" and not src.exists()
    else:
        with pytest.raises(OSError):
            journal.move_file(src, dst)
        assert not dst.exists() and src.read_bytes() == b"complete"
    assert not list(tmp_path.glob("*.tmp"))


def test_recovery_uses_private_image_and_rolls_back_live_fields():
    code = (WM / "wm_snapshot_payload.hh").read_text()
    assert code.index("IMB_dupImBuf(source)") < code.index("copy->ftype =")
    assert "source->ftype =" not in code
    assert "bytes.size() > INT_MAX" in code
    for name in ("views", "views_format", "autosave_packedfiles", "flag"):
        assert f"image.{name} = old." in code
    assert "BKE_image_clear_autosave(&image)" in code
    assert "nodes_modifier_packed_bake_free" in code
    assert "BKE_packedfile_free(*slot)" in code
    assert "BKE_packedfile_pack_all" not in (WM / "wm_snapshot_jobs.hh").read_text()
    assert "snapshot::pack_project(*bmain, reports)" in (WM / "wm_files.cc").read_text()


def test_recovery_preserves_override_and_link_state():
    code = (B / "blenloader/intern/snapshot_state.hh").read_text()
    assert "RNA_OVERRIDE_COMPARE_CREATE, &result" in code
    assert "reference->us = users" in code and "lib->runtime->parent = parent" in code


@pytest.mark.parametrize("locked", [1, 20])
def test_scanner_sharing_violation_retries_then_copies(tmp_path, monkeypatch, locked):
    from mixar.modules.session_recovery import journal

    src, dst = tmp_path / "completed.part", tmp_path / "sp-1.mixar"
    src.write_bytes(b"revision 2")
    real = journal.replace
    attempts = []

    def rename(a, b):
        attempts.append(a)
        if a == src and len(attempts) <= locked:
            error = PermissionError("scanner")
            error.winerror = 32
            raise error
        real(a, b)

    monkeypatch.setattr(journal, "replace", rename)
    journal.move_file(src, dst)
    assert dst.read_bytes() == b"revision 2" and not src.exists()
    assert 2 <= attempts.count(src) <= 4
    assert (attempts[-1] != src) == (locked > 1)


def test_turn_gate_does_not_classify_modal_names():
    jobs = (WM / "wm_snapshot_jobs.hh").read_text()
    start = jobs.split("static int start(")[1].split("static int native_start")[0]
    assert "busy(wm, turn)" not in start
    assert "unsafe" in start and "busy(wm, false)" in start
    ready = jobs.split("bool WM_snapshot_ready(")[1].split("int WM_snapshot_start")[0]
    assert "unsafe" in ready and "busy(" not in ready


def test_default_autosave_acknowledges_capture_only():
    code = (WM / "wm_files.cc").read_text().split("static wmOperatorStatus wm_save_auto_save_exec")[1]
    assert 'RNA_def_boolean(ot->srna, "wait", false' in code
    branch = code.split('!RNA_boolean_get(op->ptr, "wait")')[1].split("const bool success")[0]
    assert "snapshot::native_start" in branch and "drain(" not in branch


def test_turn_writer_barrier(tmp_path):
    """Compile the actual turn gate. It needs no modal, event or viewport reads."""
    compiler = shutil.which("c++")
    if not compiler or sys.platform == "win32":
        pytest.skip("standalone C++ compiler required")
    import re
    jobs = (WM / "wm_snapshot_jobs.hh").read_text()
    gate = jobs[jobs.index("static bool unsafe("):jobs.index("static bool busy(")]
    types = re.findall(r"WM_JOB_TYPE_\w+", gate)
    code = '''
#include <cassert>
#include <vector>
enum eWM_JobType { NONE, ''' + ", ".join(types) + ''', END };
struct {int moving=0;} G;
enum {G_TRANSFORM_WM=16};
struct PaintRuntime {bool stroke_active=false;};
struct Paint {PaintRuntime *runtime;};
struct Scene {Paint *toolsettings;};
struct PreviewImage {int active=-1;};
struct ID {PreviewImage *preview;};
struct Main {std::vector<Scene> scenes;std::vector<ID> ids;};
constexpr int NUM_ICON_SIZES=2;
int id_scans=0;
auto &MainAllIDsIterator(Main &m){++id_scans;return m.ids;}
auto BKE_previewimg_id_get(ID *id){return id->preview;}
bool BKE_previewimg_is_rendering(const PreviewImage *p,int i){return p->active==i;}
Main main_data;
Main *G_MAIN=&main_data;
struct Runtime {bool is_interface_locked=false;};
struct wmWindowManager {Runtime *runtime;};
int save_depth=0, running=NONE, visits=0;
bool WM_jobs_has_running(wmWindowManager*,void*,eWM_JobType type){return running==type;}
void BKE_paint_settings_foreach_mode(Paint *p,auto fn){++visits;fn(*p);}
''' + gate + '''
int main(){
  Runtime rt;
  wmWindowManager wm{&rt};
  PaintRuntime pen;
  Paint a{nullptr}, b{&pen};
  main_data.scenes={{&a},{&b}};
  assert(!unsafe(&wm) && visits==2);
  pen.stroke_active=true;
  assert(unsafe(&wm));
  pen.stroke_active=false;
  G.moving=G_TRANSFORM_WM;
  assert(!unsafe(&wm));
  G.moving=1;
  assert(unsafe(&wm));
  G.moving=0;
  visits=0;
  for(running=1;running<END;++running)
    if(running!=WM_JOB_TYPE_LOAD_PREVIEW)assert(unsafe(&wm));
  assert(!visits && !id_scans);
  running=WM_JOB_TYPE_LOAD_PREVIEW;
  PreviewImage icon;
  main_data.ids={{nullptr},{&icon}};
  assert(!unsafe(&wm));
  icon.active=1;
  assert(unsafe(&wm));
  running=NONE;
  save_depth=1;
  assert(unsafe(&wm));
  save_depth=0;
  assert(!unsafe(&wm));
}
'''
    source = tmp_path / "gate.cc"
    source.write_text(code)
    binary = tmp_path / "gate"
    subprocess.run([compiler, "-std=c++20", source, "-o", binary], check=True)
    subprocess.run([binary], check=True)
