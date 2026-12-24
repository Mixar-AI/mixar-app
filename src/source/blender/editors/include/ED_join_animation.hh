/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "BKE_anim_data.hh"
#include "BKE_fcurve_driver.h"
#include "BKE_object_removal.hh"
#include "DNA_anim_types.h"

namespace blender {

/* During join, actions and drivers can be copied to either destination.
 * Index owners, never curve pointers, and re-read the two growing IDs. */
class JoinAnimation {
  Map<ID *, Vector<ID *>> owners_;
  bool built_ = false;
  const bke::JoinObjectUnlink &unlink_;

 public:
  explicit JoinAnimation(const bke::JoinObjectUnlink &unlink) : unlink_(unlink) {}

  void visit(Main &main, ID &source, Object &target, FunctionRef<void(ID *, FCurve *)> callback)
  {
    if (!built_) {
      BKE_fcurves_main_cb(&main, [&](ID *id, FCurve *curve) {
        if (curve->driver && id != &target.id && id != target.data) {
          for (DriverVar &var : curve->driver->variables) {
            DRIVER_TARGETS_USED_LOOPER_BEGIN (&var) {
              if (dtar->id && dtar->id != id) {
                Vector<ID *> &owners = owners_.lookup_or_add_default(dtar->id);
                if (owners.is_empty() || owners.last() != id) {
                  owners.append(id);
                }
              }
            }
            DRIVER_TARGETS_LOOPER_END;
          }
        }
        /* Includes the global invalid-driver reset on the first armature. */
        callback(id, curve);
      });
      built_ = true;
      return;
    }
    BKE_fcurves_id_cb(&source, callback);
    if (const auto *owners = owners_.lookup_ptr(&source)) {
      for (ID *owner : *owners) {
        if (!unlink_.removed(owner)) {
          BKE_fcurves_id_cb(owner, callback);
        }
      }
    }
    BKE_fcurves_id_cb(&target.id, callback);
    BKE_fcurves_id_cb(target.data, callback);
  }
};

}  // namespace blender
