/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "BLI_mixar_lifetime_access.hh"
#include "BLI_mixar_native_access.hh"

struct ID;

/** Shared by the native kernel and audited task operations in this process. */
blender::mixar::parallel::LifetimeDomain &BKE_mixar_task_lifetime_domain();

/** Main-thread publication requires the caller's existing ownership of a live
 * Main ID. */
blender::mixar::parallel::NativeHandle BKE_mixar_task_publish(ID &id);
blender::mixar::parallel::NativeAccessRegistry &
BKE_mixar_task_access_registry();
/** Called inside an outer retirement scope, before any ID data is destroyed. */
void BKE_mixar_task_retire(ID &id);

/**
 * Native destruction boundary. Task dispatch must reject/marshal operations
 * that may destroy data BEFORE acquiring a lifetime pin. Self-pinned entry is
 * an internal protocol violation, not a recoverable partially applied deletion.
 *
 * This does not make bpy concurrent. Ordinary writes, UI readers, remapping,
 * geometry replacement and task admission still require their audited guards.
 */
class MixarTaskRetirementScope {
  blender::mixar::parallel::LifetimeDomain::Retirement retirement_;

public:
  MixarTaskRetirementScope();
};

/** Main scene replacement, including in-place memfile restoration. Drains
 * participating native accesses, invalidates every handle and advances epoch
 * before decoding. Ordinary native actor exclusion is still caller-owned. */
class MixarTaskSceneReplacementScope {
  MixarTaskRetirementScope retirement_;

public:
  MixarTaskSceneReplacementScope();
};
