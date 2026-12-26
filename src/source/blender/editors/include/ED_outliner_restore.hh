/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace blender {
/* ND_LAYER_CONTENT subtype. A distinct notifier key prevents coalescing
 * away a structural invalidation queued in the same event loop pass. */
constexpr int NS_LAYER_VALUES = 25 << 8;
}
