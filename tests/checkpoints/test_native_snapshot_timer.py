# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run native retry, generation and user-save barrier logic without Blender."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

WM = Path(__file__).parents[2] / "src/source/blender/windowmanager/intern"


def test_timer_and_publication(tmp_path):
    compiler = shutil.which(os.getenv("CXX", "c++"))
    if sys.platform == "win32" or not compiler:
        pytest.skip("requires standalone c++")
    files = (WM / "wm_files.cc").read_text()
    worker = (WM / "wm_snapshot_jobs.hh").read_text()
    timer = files[files.index("void wm_autosave_timer(Main"):files.index("void wm_autosave_delete()")]
    code = worker[worker.index("struct Job {"):worker.index("/* Timers may run")]
    code += worker[worker.index("static bool outstanding()"):worker.index("static int start(")]
    finish_ticket = worker[worker.index("void WM_snapshot_finish("):]
    source = r'''
#include <algorithm>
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
struct {struct {wmWindowManager *first(){return nullptr;}} wm;} stub;
#define G_MAIN (&stub)
#define BKE_report(...)
int removed=0;
int BLI_delete(const char *,bool,bool){return ++removed;}
namespace snapshot {
struct { void clear() {} } autosave_retry;
int save_depth=0;
bool quiet(wmWindowManager *){return safe;}
bool busy(wmWindowManager *,bool){return !safe;}
int native_start(Main *,wmWindowManager *,const char *){++attempts;return accept?1:0;}
''' + code + "\n}\nbool BLI_thread_is_main(){return true;}\n" + finish_ticket + timer + r'''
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
  jobs.clear();
  auto *slow=new Job{};
  slow->destination="autosave.mixar";slow->generation=snapshot_generation;
  jobs.push_back(slow);
  std::atomic<bool> unblock{false};
  slow->thread=std::thread([&]{
    while(!unblock.load())std::this_thread::yield();
    slow->result=1;
  });
  interrupt(&wm);
  assert(slow->cancel && !outstanding() && delay==.25);
  assert(finish(0,slow)>0 && !removed && !publications);
  unblock=true;
  slow->thread.join();
  assert(finish(0,slow)<0 && !publications);
  release(0,slow);
  assert(removed==1);
  auto *stale=new Job{};
  stale->ticket=7;
  jobs.push_back(stale);
  WM_snapshot_finish(&wm,7,false);
  assert(stale->cancel && !stale->claimed && finish(0,stale)>0);
  stale->result=1;
  assert(finish(0,stale)<0);
  release(0,stale);
  assert(removed==2);
  job.result=1;jobs.push_back(&job);
  interrupt(nullptr);
  assert(finish(0,&job)<0 && !publications);
  job.released=false;job.cancel=false;
  ++snapshot_generation;
  assert(finish(0,&job)<0 && !publications);
  job.generation=snapshot_generation;job.released=false;
  assert(finish(0,&job)<0 && publications==1 && job.claimed);
  assert(G.filepath_last_blend==job.destination);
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


def test_nonwaiting_retry_is_bounded_and_generation_scoped(tmp_path):
    compiler = shutil.which(os.getenv("CXX", "c++"))
    if sys.platform == "win32" or not compiler:
        pytest.skip("requires standalone c++")
    files = (WM / "wm_files.cc").read_text()
    op = files.split("static wmOperatorStatus wm_save_auto_save_exec")[1].split(
        "void WM_OT_save_auto_save")[0]
    assert "snapshot::autosave_retry.schedule();" in op.split("return OPERATOR_CANCELLED;")[0]
    worker = (WM / "wm_snapshot_jobs.hh").read_text()
    guards = worker[worker.index("static bool autosave_compatible("):worker.index("static int start(")]
    unit = tmp_path / "retry.cc"
    unit.write_text(r'''
#include <cassert>
#include <cstdint>
#include <fstream>
#define FILE_MAX 256
struct Mixar_StallScope {Mixar_StallScope(const char*,const char*){}};
#define USER_GLOBALUNDO 1
struct {int uiflag=1;} U;
struct Runtime {int undo_stack=1;} rt;
struct wmWindowManager {Runtime *runtime=&rt; bool file_saved=false;} window;
using Window = wmWindowManager;
bool compatible=true;
bool ED_undosys_autosave_compatible(int){return compatible;}
struct Main {struct {Window *first(){return &window;}} wm;} main_db;
Main *G_MAIN = &main_db;
uint64_t snapshot_generation = 1;
double now = 0;
double BLI_time_now_seconds(){return now;}
void wm_autosave_location(char *){}
void wm_autosave_timer_begin(Window *){}
bool registered = false;
bool BLI_timer_is_registered(uintptr_t){return registered;}
void BLI_timer_unregister(uintptr_t){registered=false;}
void BLI_timer_register(uintptr_t, double(*)(uintptr_t,void*),void*,void*,double d,bool persist){
  assert(!registered && !persist && d==.25); registered=true;
}
namespace snapshot {
bool held=true, modal=false;
double waiting_until=0;
bool outstanding(){return held;}
int save_depth=0;
bool busy(Window *,bool request){assert(!request);return modal;}
''' + guards + r'''
int attempts=0, ticket=0;
int native_start(Main *,Window *,const char *){
  ++attempts;
  if(ticket>0) std::ofstream("revision")<<1;
  return ticket;
}
}
#include "wm_autosave_retry.hh"
int main(){
  using namespace snapshot;
  auto &r=autosave_retry;
  auto fire=[&]{
    assert(registered);
    now+=.25;
    registered=r.tick(0,&r)>0;
    return registered;
  };
  r.schedule();
  assert(fire() && !attempts);
  held=false;modal=true;
  assert(fire() && !attempts);
  modal=false;
  assert(fire() && attempts==1);
  ticket=1;
  assert(!fire() && attempts==2);
  held=true;
  r.schedule();
  for(int i=0;i<80;i++){assert(fire());r.schedule();}
  held=false;compatible=false;
  assert(fire() && attempts==2);
  compatible=true;save_depth=1;
  assert(fire() && attempts==2);
  save_depth=0;waiting_until=now+1;
  assert(fire() && attempts==2);
  waiting_until=0;
  assert(!fire() && attempts==3);
  r.schedule();ticket=0;
  for(int i=0;i<39;i++){assert(fire());r.schedule();}
  modal=true;
  for(int i=0;i<80;i++)assert(fire());
  modal=false;
  assert(!fire() && attempts==43);
  r.schedule();++snapshot_generation;held=false;
  assert(!fire() && attempts==43);
  r.schedule();ticket=-1;
  assert(!fire() && attempts==44);
  r.schedule();r.clear();assert(!registered);
}
''')
    exe = tmp_path / "retry"
    subprocess.run([compiler, "-std=c++20", "-I", str(WM), str(unit), "-o", str(exe)], check=True)
    subprocess.run([str(exe)], cwd=tmp_path, check=True, timeout=5)
    assert (tmp_path / "revision").read_text() == "1"
