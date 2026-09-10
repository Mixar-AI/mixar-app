/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "BLI_mixar_node_lifetime.hh"

/** Internal metadata only. Does not grant worker access to nodes or sockets.
 * Publish/resolve only inside an existing native ownership scope. */
blender::mixar::parallel::NodeElementRegistry &BKE_mixar_node_elements();
/** No native pointer dereference, allocation, Python call or callback. */
void BKE_mixar_node_element_retire(void *pointer);
