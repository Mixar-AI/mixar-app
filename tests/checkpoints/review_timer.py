# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

from pathlib import Path
root=Path(__file__).resolve().parents[2]
w=root/'src/source/blender/windowmanager/intern'
jobs=(w/'wm_snapshot_jobs.hh').read_text()
files=(w/'wm_files.cc').read_text()
stub=(root/'tests/checkpoints/test_native_snapshot_timer.py').read_text().split("source = r'''",1)[1].split('double BLI_time_now_seconds()',1)[0]
stub=stub.replace('struct RT {','struct wmEvent {int xy[2]{};}; struct RT {wmEvent *eventstate=nullptr; uint64_t eventstate_prev_press_time_ms=0;').replace('struct wmWindow {RT *runtime;','struct wmWindow {RT *runtime; bool active=true; int winid=1;')
stub+='''
#include <algorithm>
#include <cstdio>
#include <fstream>
double now=1;
double BLI_time_now_seconds(){return now;}
int BLI_delete(const char *path,bool,bool){return std::remove(path);}
struct {struct {wmWindowManager* first(){return nullptr;}} wm;} main_stub;
#define G_MAIN (&main_stub)
#define BKE_report(...)
bool BLI_thread_is_main(){return true;}
namespace snapshot {
struct { void clear() {} } autosave_retry;
int save_depth=0;
'''
stub+=jobs[jobs.index('struct Job {'):jobs.index('static bool unsafe(')]
stub+='''bool busy(wmWindowManager *wm,bool turn){return !turn && !quiet(wm);}
int native_start(Main *,wmWindowManager *,const char *){++attempts;return 1;}
'''
stub+=jobs[jobs.index('static bool outstanding()'):jobs.index('static int start(')]+'}\n'
stub+=jobs[jobs.index('int WM_snapshot_poll('):jobs.index('void WM_snapshot_finish(')]
stub+=files[files.index('void wm_autosave_timer(Main'):files.index('void wm_autosave_delete()')]
stub+='''
int main(){
 Main m; RT rt; wmEvent state;rt.eventstate=&state;
 wmWindowManager wm{{wmWindow{&rt}},&rt};
 compatible=true;
 wmTimer tick{60.0};
 for(int i=0;i<300;i++){
   now+=4;
   wm_autosave_timer(&m,&wm,&tick);
   tick.time_step=delay;
   if(!snapshot::busy(&wm,false))++attempts;
 }
 printf("1200s idle input at 4s/loop: attempts=%d fallback=%d next=%.2f\\n",attempts,syncs,delay);
 now+=.25;wm_autosave_timer(&m,&wm,&tick);
 printf("after 250ms loop: attempts=%d\\n",attempts);
 using namespace snapshot;
 Job* older=new Job{}; older->ticket=1;jobs.push_back(older);
 Job* newer=new Job{};newer->ticket=2;jobs.push_back(newer);
 newer->staging="second.part";
 std::ofstream(newer->staging)<<"saved";
 newer->result=1;
 for(int i=0;i<=2401;i++){
   now+=.25;
   assert(WM_snapshot_poll(&wm,1,false)==0);
   if(finish(0,newer)<0){release(0,newer);break;}
 }
 older->result=1;
 assert(WM_snapshot_poll(&wm,1,false)==1);
 for(int i=0;i<2402;++i){
   now+=.25;
   if(i%120==0) assert(WM_snapshot_poll(&wm,1,false)==-1);
   assert(finish(0,older)>0 && finish(0,newer)>0);
 }
 release(0,older);
 assert(finish(0,newer)>0);
 now+=599;
 assert(finish(0,newer)>0);
 printf("second job after 600.25s waiting: file=%d poll=%d\\n",int(std::ifstream("second.part").good()),WM_snapshot_poll(&wm,2,false));
}
'''
Path('check_timer.cc').write_text(stub)
