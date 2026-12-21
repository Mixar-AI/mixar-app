/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup GHOST
 *
 * Mixar: GHOST-owned macOS glass behind a GPU window. See
 * `GHOST_MixarGlassCocoa.mm` for the retained Metal content-view lifecycle.
 */

#pragma once

#ifdef __OBJC__

@class NSWindow;
@class NSView;

bool Mixar_CocoaGlassSetEnabled(NSWindow *win, bool enable);
void Mixar_CocoaGlassSyncRadius(NSWindow *win, float radius);
/** Flip this view's CAMetalLayer so WindowServer honours per-pixel alpha. */
void Mixar_CocoaGlassAllowMetalAlpha(NSView *host);
/** Store (or, with no polygons, clear) a capsule-plus-ornament window shape:
 * the capsule starts `top_inset` points below the top and `left_inset` /
 * `right_inset` points in from the sides, polygons are in points,
 * y down from the top-left. #Mixar_CocoaOrnamentApply masks the current
 * content view with it, and runs again whenever the glass replaces that view. */
void Mixar_CocoaOrnamentSet(NSWindow *win,
                            float radius,
                            float top_inset,
                            float left_inset,
                            float right_inset,
                            const float *xy,
                            const int *counts,
                            int polygon_count);
void Mixar_CocoaOrnamentApply(NSWindow *win);

#endif
