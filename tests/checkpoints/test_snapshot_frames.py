# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise production scheduling with a compressor held at explicit barriers."""

from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).parents[2] / "src/source/blender"
D = ROOT / "blenloader/intern"


def test_waiters_bypass_background_serialization():
    source = (ROOT / "windowmanager/intern/wm_files.cc").read_text()
    final = source.split("static bool wm_recovery_final(")[1].split("static char quit_autosave")[0]
    assert final.index("snapshot::interrupt(nullptr)") < final.index("return wm_recovery_sync")
    assert "snapshot::native_start" not in final
    assert "quit_written = wm_recovery_final" in source
    jobs = (ROOT / "windowmanager/intern/wm_snapshot_jobs.hh").read_text()
    assert jobs.count("job->waiting.store(true)") == jobs.count("job->thread.join()") == 2


@pytest.mark.parametrize("cores", [2, 4])
def test_promote_mid_frame_release_in_order_and_cancel(tmp_path, cores):
    compiler = shutil.which("c++")
    if sys.platform == "win32" or not compiler:
        pytest.skip("requires standalone c++")
    body = (D / "snapshot_frames.hh").read_text().replace("std::thread::hardware_concurrency()", f"{cores}u")
    body = body.replace("BLI_system_thread_count()", str(cores))
    code = r'''
#include <algorithm>
#include <atomic>
#include <cassert>
#include <chrono>
#include <climits>
#include <condition_variable>
#include <cstdint>
#include <cstring>
#include <memory>
#include <mutex>
#include <thread>
#include <vector>
// Refuse to schedule a demoted worker once it owns a frame.
#define WIN32 1
thread_local bool demoted = false;
#define SetThreadPriority(...) (demoted = true)
#define setpriority(...) (demoted = true)
#define pthread_set_qos_class_self_np(...) (demoted = true)
#define ENDIAN_ORDER 1
#define L_ENDIAN 1
#define ZSTD_COMPRESSION_LEVEL 3
struct BlendSnapshot {
  static constexpr size_t compression_size = 32, frame_size=16;
  struct Slab {std::unique_ptr<char[]> data;size_t last_chunk;};
  struct Chunk {std::unique_ptr<char[]> owner;const char *data;size_t size;};
  std::vector<Chunk> chunks;
  std::vector<Slab> slabs;
  size_t refunded=0;
  void refund(size_t bytes){refunded+=bytes;}
  BlendSnapshot() {
    for (int i=0;i<16;++i) {
      std::unique_ptr<char[]> p(new char[32]);
      memset(p.get(),i,32);
      const char *ptr=p.get();
      chunks.push_back({std::move(p),ptr,32});
    }
  }
};
std::mutex gate;
std::condition_variable event;
int entered=0;
std::atomic<bool> urgency{false}, cancelled{false};
struct ZSTD_CCtx {};
ZSTD_CCtx *ZSTD_createCCtx(){return new ZSTD_CCtx;}
void ZSTD_freeCCtx(ZSTD_CCtx *p){delete p;}
bool ZSTD_isError(size_t){return false;}
size_t ZSTD_compressBound(size_t size){return size;}
size_t ZSTD_compressCCtx(ZSTD_CCtx*,void *out,size_t,const void *p,size_t n,int) {
  std::unique_lock lock(gate);
  ++entered;
  event.notify_all();
  int i=*(const char *)p;
  if (i < 2) {
    event.wait(lock, []{return urgency.load() || cancelled.load();});
    // A normal thread can resume after the scheduling barrier. A background
    // thread stays parked even when other compressors can take later frames.
    if (demoted) event.wait(lock, []{return false;});
    if (!cancelled && CORES > 2) event.wait(lock, []{return entered>=4;});
  }
  memcpy(out,p,n);
  return n;
}
'''.replace('CORES', str(cores)) + body + r'''
int main(){
  BlendSnapshot s;
  int written=0;
  std::thread waiter([]{
    std::unique_lock lock(gate);
    event.wait(lock,[]{return entered>=2;});
    assert(entered==2);
    urgency=true;
    event.notify_all();
  });
  {
    SnapshotFrames frames(s,cancelled,urgency);
    bool ok=frames.write([&](const void *p,size_t n){
      if(written<16) {
        assert(n==32 && *(const char *)p==written);
        assert(s.refunded==32*written);
        ++written;
      }
      return true;
    });
    assert(ok && written==16 && s.refunded==512);
  }
  waiter.join();
  entered=0;
  urgency=false;
  std::thread closer([]{
    std::unique_lock lock(gate);
    event.wait(lock,[]{return entered==2;});
    cancelled=true;
    event.notify_all();
  });
  {
    BlendSnapshot closing;
    SnapshotFrames frames(closing,cancelled,urgency);
    assert(!frames.write([](const void *,size_t){assert(false); return false;}));
  }  // joining both workers must finish without scheduling a background thread
  closer.join();
  urgency=true;
  for(bool fail:{false,true}){
    BlendSnapshot again;
    cancelled=false;
    SnapshotFrames frames(again,cancelled,urgency);
    int calls=0;
    assert(!frames.write([&](const void *,size_t){
      ++calls;
      cancelled=!fail;
      return !fail;
    }));
    assert(calls==1);
  }
}
'''
    unit = tmp_path / "frames.cc"
    unit.write_text(code)
    exe = tmp_path / "frames"
    subprocess.run([compiler, "-std=c++20", "-pthread", "-include", "pthread.h",
                    str(unit), "-o", str(exe)], check=True)
    subprocess.run([str(exe)], check=True, timeout=10)
