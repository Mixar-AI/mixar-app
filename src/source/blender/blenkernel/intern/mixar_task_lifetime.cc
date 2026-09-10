/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "BKE_mixar_task_lifetime.hh"
#include "BKE_mixar_node_lifetime.hh"

#include <cstdio>
#include <cstdlib>

#include "BLI_threads.h"
#include "DNA_ID.h"

blender::mixar::parallel::NodeElementRegistry &BKE_mixar_node_elements() {
  static blender::mixar::parallel::NodeElementRegistry registry;
  return registry;
}
void BKE_mixar_node_element_retire(void *pointer) {
  BKE_mixar_node_elements().retire(pointer);
}

blender::mixar::parallel::LifetimeDomain &BKE_mixar_task_lifetime_domain() {
  static blender::mixar::parallel::LifetimeDomain domain;
  return domain;
}

blender::mixar::parallel::NativeAccessRegistry &
BKE_mixar_task_access_registry() {
  static blender::mixar::parallel::NativeAccessRegistry registry(
      BKE_mixar_task_lifetime_domain());
  return registry;
}

blender::mixar::parallel::NativeHandle BKE_mixar_task_publish(ID &id) {
  if (!BLI_thread_is_main() || (id.tag & ID_TAG_NO_MAIN) != 0) {
    return {};
  }
  return BKE_mixar_task_access_registry().publish(&id, id.session_uid);
}

void BKE_mixar_task_retire(ID &id) {
  if (!BKE_mixar_task_access_registry().retire(&id, id.session_uid)) {
    std::fputs("Mixar: task attempted handle retirement while holding a "
               "lifetime pin\n",
               stderr);
    std::abort();
  }
}

MixarTaskRetirementScope::MixarTaskRetirementScope()
    : retirement_(BKE_mixar_task_lifetime_domain()) {
  if (!retirement_) {
    /* Continuing would invalidate memory promised to the caller's own pin;
     * waiting would deadlock. No public script API can create these pins. */
    std::fputs("Mixar: task attempted native destruction while holding a "
               "lifetime pin\n",
               stderr);
    std::abort();
  }
}

MixarTaskSceneReplacementScope::MixarTaskSceneReplacementScope() {
  if (!BKE_mixar_task_access_registry().invalidate_scene()) {
    std::fputs("Mixar: scene replacement could not invalidate task epoch\n",
               stderr);
    std::abort();
  }
  BKE_mixar_node_elements().invalidate_scene();
}
