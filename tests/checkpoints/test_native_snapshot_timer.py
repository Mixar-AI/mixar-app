# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run native retry, generation and user-save barrier logic without Blender."""

from pathlib import Path
import shutil
import subprocess
import sys

import pytest

WM = Path(__file__).parents[2] / "src/source/blender/windowmanager/intern"


def test_timer_and_publication(tmp_path):
    compiler = shutil.which("c++")
    if sys.platform == "win32" or not compiler:
        pytest.skip("requires standalone c++")
    files = (WM / "wm_files.cc").read_text()
    worker = (WM / "wm_snapshot_jobs.hh").read_text()
    timer = files[files.index("void wm_autosave_timer(Main"):files.index("void wm_autosave_delete()")]
    code = worker[worker.index("struct Job {"):worker.index("static void release(")]
    code += worker[worker.index("static bool publish("):worker.index("static double finish(")]
    code += worker[worker.index("static bool outstanding()"):worker.index("static int start(")]
    source = r'''
#include <atomic>
#include <cassert>
#include <cstdint>
#include <string>
#include <thread>
#include <vector>
#define FILE_MAX 512
#define STRNCPY(dst,src) dst=src
struct {std::string filepath_last_blend;} G;
#define WM_HANDLER_TYPE_OP 1
#define USER_GLOBALUNDO 1
#define CLOG_WARN(...)
struct Mixar_StallScope {Mixar_StallScope(const char*,const char*){}};
struct Main {};
struct wmTimer {double time_step=0.25;};
struct wmEventHandler {int type;};
struct wmEventHandler_Op {void *op;};
struct RT {std::vector<wmEventHandler> modalhandlers; int undo_stack=1,reports=0;};
struct wmWindow {RT *runtime;};
struct wmWindowManager {
  std::vector<wmWindow> windows;
  RT *runtime;
  bool file_saved=false,autosave_scheduled=false;
};
struct {int uiflag=1;} U;
uint64_t snapshot_generation=0;
bool safe=false, compatible=false, accept=false;
int syncs=0, attempts=0, publications=0;
double delay=0;
bool wm_autosave_modal_op_is_passive(void *){return false;}
void wm_autosave_location(char *){}
void wm_autosave_timer_begin_ex(wmWindowManager *,double next){delay=next;}
void wm_autosave_timer_begin(wmWindowManager *){delay=60;}
void wm_autosave_timer_end(wmWindowManager *){delay=0;}
bool ED_undosys_autosave_compatible(int){return compatible;}
void WM_report_banner_show(wmWindowManager *,void *){}
bool wm_recovery_sync(wmWindowManager *,Main *,const char *,int *){++syncs;return true;}
bool BLI_is_dir(const char *){return false;}
int BLI_rename_overwrite(const char *,const char *){++publications;return 0;}
double BLI_time_now_seconds(){return 1;}
namespace snapshot {
int save_depth=0;
bool quiet(wmWindowManager *){return safe;}
bool busy(wmWindowManager *,bool){return !safe;}
int native_start(Main *,wmWindowManager *,const char *){++attempts;return accept?1:0;}
''' + code + "\n}\n" + timer + r'''
int main(){
  Main m;
  RT rt;
  wmWindowManager wm{{},&rt};
  wmTimer tick;
  auto fire=[&]{wm_autosave_timer(&m,&wm,&tick);};
  fire();
  assert(wm.autosave_scheduled && !attempts);
  compatible=true;
  for(int i=0;i<15;i++)fire();
  assert(!attempts && !syncs && delay==.25);
  safe=true;
  fire();fire();
  assert(attempts==2 && !syncs);
  ++snapshot_generation;
  fire();fire();fire();
  assert(attempts==5 && syncs==1 && delay==60);
  U.uiflag=0;compatible=false;accept=true;
  fire();
  assert(attempts==6 && syncs==1 && delay==60);
  using namespace snapshot;
  Job job{};
  job.destination="autosave.mixar";job.generation=snapshot_generation;
  jobs.push_back(&job);
  for(int i=0;i<10;i++)fire();
  assert(attempts==6 && syncs==1);
  job.thread=std::thread([&]{while(!job.cancel.load())std::this_thread::yield();job.result=-1;});
  interrupt(&wm);
  assert(!job.thread.joinable() && !publications && job.released && delay==.25);
  job.released=false;job.cancel=false;job.result=1;
  ++snapshot_generation;
  assert(!drain(false) && !publications);
  job.generation=snapshot_generation;job.released=false;
  assert(drain(false) && publications==1 && job.claimed);
  assert(!drain(false) && publications==1 && G.filepath_last_blend==job.destination);
  ++save_depth;
  fire();
  assert(attempts==6);
}
'''
    unit = tmp_path / "timer.cc"
    unit.write_text(source)
    binary = tmp_path / "timer"
    subprocess.run([compiler, "-std=c++20", "-pthread", str(unit), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True, timeout=10)


def test_save_and_quit_barriers():
    files = (WM / "wm_files.cc").read_text()
    save = files[files.index("static bool wm_file_write(bContext"):]
    assert save.index("snapshot::UserSave") < save.index("BKE_CB_EVT_SAVE_PRE")
    assert "snapshot_generation++;\n    snapshot::interrupt(nullptr);" in files
    quit_code = (WM / "wm_init_exit.cc").read_text()
    assert quit_code.index("WM_snapshot_quit(") < quit_code.index("BLI_timer_free();")
    assert "if (quit_written || (U.uiflag & USER_GLOBALUNDO))" in files
