/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited */
/* SPDX-License-Identifier: GPL-2.0-or-later */
#include <atomic>
#include <cassert>
#include <semaphore>
#include <thread>

struct Scene {
  struct {
    int cfra = 1, subframe = 0, frame_step = 1;
  } r;
  struct {
    void *next = nullptr;
  } id;
  mutable std::atomic<int> syncs{0};
};
struct Main {
  struct {
    Scene scene;
    const Scene *first() const { return &scene; }
  } scenes;
  mutable std::atomic<int> local_syncs{0};
};
struct RenderJob {
  Main *main;
  const Scene *scene;
  bool inspection;
  bool *stop, *do_update;
  float *progress;
  bool anim = false;
  int re{}, reports{}, single_layer{}, camera_override{}, frame_start{}, frame_end{}, write_still{};
};
struct wmJobWorkerStatus {
  bool stop{}, do_update{};
  float progress{};
};

bool BKE_scene_view_layers_synced_ensure(const Main &, const Scene *scene)
{
  scene->syncs++;
  return true;
}
bool BKE_layer_collection_local_sync_all(const Main *main)
{
  main->local_syncs++;
  return true;
}
void RE_SetReports(int, ...) {}
void RE_RenderAnim(...) { assert(false); }
void RE_RenderFrame(int, Main *main, ...);

#include "inspection.inc"

std::binary_semaphore entered(0), edited(0);
Main unrelated;
void RE_RenderFrame(int, Main *main, ...)
{
  entered.release();
  edited.acquire();
  /* Engine frame evaluation after a main-thread edit. */
  assert(BKE_main_view_layers_synced_ensure(main));
  assert(BKE_main_view_layers_synced_ensure(&unrelated));
}

int main()
{
  for (bool inspection : {false, true}) {
    Main document;
    RenderJob job{&document, document.scenes.first(), inspection};
    std::thread worker([&] {
      wmJobWorkerStatus status;
      render_startjob(&job, &status);
      /* The scope must also end before this thread does other work. */
      assert(BKE_main_view_layers_synced_ensure(&document));
    });
    entered.acquire();
    assert(BKE_main_view_layers_synced_ensure(&document));
    assert(document.scenes.scene.syncs == 1 && document.local_syncs == 1);
    edited.release();
    worker.join();
    assert(document.scenes.scene.syncs == (inspection ? 2 : 3));
    assert(document.local_syncs == document.scenes.scene.syncs.load());
  }
  assert(unrelated.scenes.scene.syncs == 2 && unrelated.local_syncs == 2);
}
