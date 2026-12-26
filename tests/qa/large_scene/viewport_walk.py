# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hold the current view layer's evaluated viewport graph across a scripted walk."""
import json
import sys
from time import perf_counter

import bpy


def counts():
    # Older comparison binaries supply only native trace lines.
    raw = getattr(bpy.context.window_manager, "mixar_graph_counts", None)
    return tuple(json.loads(raw)) if raw is not None else ()


class ViewportWalk:
    def __init__(self):
        ctx = bpy.context
        self.graph = ctx.evaluated_depsgraph_get()
        self.pointer = self.graph.as_pointer()
        if hasattr(ctx.window_manager, "mixar_graph_watch"):
            ctx.window_manager.mixar_graph_watch()
        assert self.pointer and self.graph.mode == 'VIEWPORT'
        assert ctx.view_layer.depsgraph.as_pointer() == self.pointer
        self.posts = []
        self.passes = []
        print("HEADLESS_VIEWPORT", len(ctx.scene.objects), ctx.view_layer.name, flush=True)

    def consumer(self, scene, graph):
        self.posts.append((scene.session_uid, graph.mode, graph.as_pointer()))

    def __enter__(self):
        bpy.app.handlers.depsgraph_update_post.append(self.consumer)
        return self

    def __exit__(self, *_):
        bpy.app.handlers.depsgraph_update_post.remove(self.consumer)

    def step(self, key, index, walk, op):
        before = counts()
        posts = len(self.posts)
        print("GRAPH_BEGIN", key, index, file=sys.stderr, flush=True)
        start = perf_counter()
        walk(op)
        elapsed = (perf_counter() - start) * 1000
        # Only inspect counters and the callback record here. Requesting a graph
        # could hide a missing post-update before the caller reads originals.
        delta = tuple(a - b for a, b in zip(counts(), before))
        print("GRAPH_STEP", key, index, elapsed, *delta, file=sys.stderr, flush=True)
        assert self.posts[posts:] == [(bpy.context.scene.session_uid, 'VIEWPORT', self.pointer)], (
            key, index, self.posts[posts:])
        self.passes.append(delta)
        return elapsed
