# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run the native turn capture and callback protocol without Blender."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


def test_turn_capture_handlers(tmp_path):
    compiler = shutil.which(os.getenv("CXX", "c++"))
    if not compiler or sys.platform == "win32":
        pytest.skip("requires standalone c++")
    path = Path(__file__).parents[2] / "src/source/blender/windowmanager/intern/wm_snapshot_jobs.hh"
    source = path.read_text()
    declarations = source[source.index("struct Job {"):source.index("static void release(")]
    cancel = source[source.index("static void cancel_job("):source.index("static void interrupt(")]
    start = source[source.index("static int start("):source.index("static int native_start(")]
    program = r'''
#include <algorithm>
#include <atomic>
#include <cassert>
#include <climits>
#include <cstdint>
#include <memory>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
template<class F> struct Defer { F fn; ~Defer(){fn();} };
#define CONCAT_(a,b) a##b
#define CONCAT(a,b) CONCAT_(a,b)
#define BLI_SCOPED_DEFER(fn) Defer CONCAT(defer_,__LINE__){fn}
struct Mixar_StallScope {Mixar_StallScope(const char*,const char*){}};
struct BlendSaveProfile {BlendSaveProfile(const char*){} void mark(const char*){}};
struct ReportList {};
struct Runtime {ReportList reports;};
struct wmWindowManager {Runtime *runtime;};
Runtime rt;
wmWindowManager wm{&rt};
struct Main {struct {wmWindowManager *first(){return &::wm;}} wm;} doc, replacement;
Main *G_MAIN=&doc;
struct {int fileflags=0;} G;
enum {G_FILE_AUTOPACK=1,G_FILE_RECOVER_WRITE=2,G_FILE_COMPRESS=4};
enum eCbEvent {BKE_CB_EVT_SAVE_PRE,BKE_CB_EVT_SAVE_POST,BKE_CB_EVT_SAVE_POST_FAIL};
enum Case {NORMAL,FULL,ERROR,THROWS,RENDER,LOAD_PRE,LOAD_POST,SAVE_PRE,SAVE_POST};
Case scenario;
int save_depth=0, value=0, stored=0;
uint64_t snapshot_generation=0;
bool rendering=false, linked=true, temporary=false;
double quiet_deadline=0;
std::string events;
bool BLO_snapshot_room(){return true;}
bool unsafe(wmWindowManager*){return save_depth || rendering;}
bool busy(wmWindowManager*,bool){return false;}
bool outstanding(){return false;}
double BLI_time_now_seconds(){return 1;}
struct Payload {
  Payload(){temporary=true;}
  ~Payload(){temporary=false;}
  void autopack(Main&, ReportList*){}
  void recovery(Main&, ReportList*){}
};
void flush_edits(Main*){}
using AgentBubbleWriteStash=int;
int wm_agent_bubble_windows_unlink_for_write(Main*,wmWindowManager*){linked=false;return 0;}
void wm_agent_bubble_windows_relink_after_write(Main*,wmWindowManager*,int){linked=true;}
struct BlendSnapshot {};
std::shared_ptr<BlendSnapshot> BLO_snapshot_capture(Main*,const char*,int,ReportList*,bool &full,bool){
  assert(!linked && temporary && !rendering);
  if(scenario==THROWS)throw std::runtime_error("serialize");
  if(scenario==FULL || scenario==ERROR){full=scenario==FULL;return {};}
  stored=value;
  return std::make_shared<BlendSnapshot>();
}
bool BLO_snapshot_write(BlendSnapshot&,const char*,std::atomic<bool>&,std::atomic<bool>&){return true;}
#define BLI_timer_register(...)
void BKE_callback_exec_string(Main*,const char*,eCbEvent);
''' + declarations + cancel + start + r'''
void BKE_callback_exec_string(Main *main,const char *name,eCbEvent event){
  assert(main==G_MAIN && linked && !temporary && save_depth==1);
  assert(std::string(name)=="ticket.tmp.mixar");
  assert(start(main,&wm,"nested.part","",true)==0);
  if(event==BKE_CB_EVT_SAVE_PRE){
    events+="P"; value=42;
    if(scenario==RENDER)rendering=true;
    if(scenario==SAVE_PRE)++snapshot_generation;
    if(scenario==LOAD_PRE){G_MAIN=&replacement;++snapshot_generation;}
  }
  else {
    events+=event==BKE_CB_EVT_SAVE_POST ? "S" : "F";
    value=0;
    if(scenario==LOAD_POST){G_MAIN=&replacement;++snapshot_generation;}
    if(scenario==SAVE_POST)++snapshot_generation;
  }
}
int main(){
  for(Case mode:{NORMAL,FULL,ERROR,THROWS,RENDER,LOAD_PRE,LOAD_POST,SAVE_PRE,SAVE_POST}){
    scenario=mode;G_MAIN=&doc;rendering=false;events.clear();stored=value=0;
    int result=start(&doc,&wm,"ticket.part","",true);
    assert(!save_depth && linked && !temporary);
    if(mode==NORMAL || mode==LOAD_POST || mode==SAVE_POST){
      assert(events=="PS" && stored==42 && value==0 && jobs.size()==1);
      Job *job=jobs.front();
      job->thread.join();
      assert((result>0)==(mode==NORMAL));
      assert(job->cancel.load()==(mode!=NORMAL));
      delete job;jobs.clear();
    }
    else {
      assert(result<=0 && jobs.empty() && stored==0);
      assert(events==(mode==LOAD_PRE?"P":"PF"));
    }
  }
}
'''
    unit = tmp_path / "callbacks.cc"
    unit.write_text(program)
    binary = tmp_path / "callbacks"
    subprocess.run([compiler, "-std=c++20", "-pthread", str(unit), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True, timeout=5)
