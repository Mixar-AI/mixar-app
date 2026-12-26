# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Detached geometry for one inspection. No Blender state may cross into this module."""

import numpy as np

MESH, GEOMETRY, HELPER, HIDDEN = 1, 2, 4, 8


def transform(matrix, points):
    """Match Matrix @ Vector including the rounding of each product."""
    result = (matrix[..., 0, None, :3] * points[..., :1]).astype(np.float64)
    for axis in (1, 2):
        result += matrix[..., axis, None, :3] * points[..., axis:axis+1]
    return (result + matrix[..., 3, None, :3]).astype(np.float32)


def _overlap(lo, hi, qlo, qhi, eps=0., *, counts=False):
    """Query a median-split hierarchy in batches. Count entire contained
    subtrees for shells, stop on the first contact for focus. Preserve the
    original subtraction order at tolerance boundaries."""
    result = np.zeros(len(qlo), dtype=np.int64 if counts else bool)

    def visit(ids, queries):
        if not len(queries):
            return
        low, high = lo[ids].min(0), hi[ids].max(0)
        lower, upper = qlo[queries], qhi[queries]
        hit = ((lower - eps <= high) & (low - eps <= upper)).all(1)
        if counts:
            inside = ((lower <= low) & (high <= upper)).all(1)
            result[queries[inside]] += len(ids)
            hit &= ~inside
        queries = queries[hit]
        if not len(queries):
            return
        if len(ids) <= 16:
            for start in range(0, len(queries), 4096):
                batch = queries[start:start+4096]
                hits = ((qlo[batch, None] - eps <= hi[ids]) &
                        (lo[ids] - eps <= qhi[batch, None])).all(2)
                result[batch] += hits.sum(1) if counts else hits.any(1)
            return
        axis = (high - low).argmax()
        middle = len(ids) // 2
        ids = ids[np.argpartition(lo[ids, axis] + hi[ids, axis], middle)]
        visit(ids[:middle], queries)
        visit(ids[middle:], queries if counts else queries[~result[queries]])

    if len(lo):
        visit(np.arange(len(lo)), np.arange(len(qlo)))
    return result


def _union(lo, hi, ids):
    if not len(ids):
        return None
    return lo[ids].min(0).tolist(), hi[ids].max(0).tolist()


def _bounds_dict(box):
    return {key: [round(v, 4) for v in point]
            for key, point in zip(('min', 'max'), box)} if box else None


def _pixels(points, camera, width, height):
    matrix, frame, ortho = camera
    local = transform(matrix, points)
    z = -local[..., 2]
    valid = z > 0
    if ortho:
        gate = frame[:, :2]
    else:
        # Vector division multiplies by the float reciprocal. The final NDC
        # is rounded to float before Python scales and truncates to a pixel.
        divisor = (frame[:, 2].astype(float) /
                   np.where(valid, z, 1.)[..., None]).astype('f')
        gate = -frame[:, :2] * (np.float32(1) / divisor[..., None])
    a = gate[..., 2, 0].astype(float)
    b = gate[..., 1, 1].astype(float)
    x = ((local[..., 0] - a) / (gate[..., 1, 0] - a)).astype('f').astype(float)
    y = ((local[..., 1] - b) / (gate[..., 0, 1] - b)).astype('f').astype(float)
    return np.stack((np.trunc(x * width), np.trunc((1-y) * height)), axis=-1), valid


class Geometry:
    """File order for descendants, scene order for labels and touching,
    evaluated instance order for the extra content appended after geometry."""

    def __init__(self, snapshot):
        rows, names, points, order, instances = snapshot
        self.names = names.decode('utf8', 'surrogateescape').split('\0')
        rows = np.frombuffer(rows, '=u4').reshape(-1, 3)
        self.uid, parents, self.flags = rows.T
        index = {uid: i for i, uid in enumerate(self.uid.tolist())}
        self.children = {}
        self.parent = {}
        for child in np.flatnonzero(parents).tolist():
            parent = index[int(parents[child])]
            self.parent[child] = parent
            self.children.setdefault(parent, []).append(child)
        self.roots = np.arange(len(rows))
        for child, parent in self.parent.items():
            self.roots[child] = parent
        # Pointer jumping works for arbitrarily deep hierarchies.
        for _ in range(len(rows).bit_length() + 1):
            roots = self.roots[self.roots]
            if np.array_equal(roots, self.roots):
                break
            self.roots = roots

        scene_ids, visible = np.frombuffer(order, '=u4').reshape(-1, 2).T
        self.scene = np.array([index[i] for i in scene_ids.tolist()], dtype=int)
        geo = (self.flags & GEOMETRY) != 0
        self.points = np.zeros((len(rows), 8, 3), 'f')
        self.points[geo] = np.frombuffer(points, 'f').reshape(-1, 8, 3)
        self.content = self.scene[geo[self.scene] & visible.astype(bool)]
        self.label = (self.flags & MESH) != 0
        if instances:
            records = np.frombuffer(instances, [('uid', '=u4'), ('p', 'f', (8, 3))])
            owners, first, inverse = np.unique(records['uid'], return_index=True, return_inverse=True)
            ids = np.array([index[i] for i in owners.tolist()])
            low, high = np.full((len(ids), 3), np.inf), np.full((len(ids), 3), -np.inf)
            np.minimum.at(low, inverse, records['p'].min(1))
            np.maximum.at(high, inverse, records['p'].max(1))
            self.instance_meshes = {i: self.points[i].copy() for i in ids if self.label[i]}
            for j in range(8):
                self.points[ids, j] = np.where([j & 4, j & 2, j & 1], high, low)
            self.label[ids] = True
            extra = ids[first.argsort()]
            self.content = np.concatenate((self.content, extra[~geo[extra]]))
        self.lo, self.hi = self.points.min(1).astype(float), self.points.max(1).astype(float)
        self.label &= (self.flags & HIDDEN) == 0
        self.shells = np.empty(0, int)

    def candidates(self):
        meshes = self.content[(self.flags[self.content] & MESH) != 0]
        names = {}
        groups = np.array([names.setdefault(self.names[i], len(names))
                           for i in self.roots[meshes]], dtype=int)
        if len(names) < 3:
            return b''
        lo, hi = np.full((len(names), 3), np.inf), np.full((len(names), 3), -np.inf)
        lower, upper = self.lo[meshes], self.hi[meshes]
        if getattr(self, 'instance_meshes', None):
            for j, i in enumerate(meshes):
                raw = self.instance_meshes.get(i)
                if raw is not None:
                    lower[j], upper[j] = raw.min(0), raw.max(0)
        np.minimum.at(lo, groups, lower)
        np.maximum.at(hi, groups, upper)
        centers = ((lo.astype('f') + hi.astype('f')) * .5).astype(float)
        extent = hi - lo
        margin = .02 * np.maximum(extent[:, :2].max(1), 1e-6)[:, None]
        lower, upper = lo - margin, hi + margin
        # A box containing a majority including itself must span each median.
        median = np.median(centers, axis=0)
        tall = extent[:, 2] >= .5 * (hi[:, 2].max() - lo[:, 2].min())
        ids = np.flatnonzero(tall & ((lower <= median) & (upper >= median)).all(1))
        inside = _overlap(centers, centers, lower[ids], upper[ids], counts=True) - 1
        candidate = np.zeros(len(names), bool)
        candidate[ids[inside >= max(2, .6 * (len(names) - 1))]] = True
        if not candidate.any():
            return b''
        self.shell_data = meshes, groups, lo, hi, candidate
        return self.uid[meshes[candidate[groups]]].tobytes()

    def hollow(self, samples):
        meshes, groups, lo, hi, candidate = self.shell_data
        records = np.frombuffer(samples, [('uid', '=u4'), ('p', 'f', 3)])
        lookup = dict(zip(self.uid[meshes].tolist(), groups.tolist()))
        group = np.array([lookup[i] for i in records['uid'].tolist()], dtype=int)
        eps = .03 * np.maximum((hi-lo).max(1), 1e-6)
        near = np.minimum(records['p'] - lo[group], hi[group] - records['p']).min(1) <= eps[group]
        total = np.bincount(group, minlength=len(lo))
        hits = np.bincount(group[near], minlength=len(lo))
        valid = candidate & (total > 0) & (hits / np.maximum(1, total) >= .7)
        self.shells = meshes[valid[groups]]
        del self.shell_data

    def focus(self, content, requested, touching):
        by_name = {}
        for i, name in enumerate(self.names[:-1]):
            by_name.setdefault(name, i)
        active = set(content.tolist())
        ancestors = active.copy()
        for node in active:
            while node in self.parent:
                node = self.parent[node]
                if node in ancestors:
                    break
                ancestors.add(node)
        focus, missing, seen = [], [], set()
        for name in requested:
            root = by_name.get(name)
            if root not in ancestors:
                missing.append(name)
                continue
            stack = [root]
            while stack:
                node = stack.pop()
                if node in seen:
                    continue
                seen.add(node)
                if node in active:
                    focus.append(node)
                stack.extend(reversed(self.children.get(node, ())))
        if not focus:
            raise ValueError('inspection_focus_not_found')
        others = content[~np.isin(content, focus)]
        contacts = []
        if touching and len(others):
            contacts = others[_overlap(self.lo[focus], self.hi[focus],
                                      self.lo[others], self.hi[others], .01)].tolist()

        def ranges(ids):
            return [dict(name=self.names[i], min_z=round(float(self.lo[i, 2]), 4),
                         max_z=round(float(self.hi[i, 2]), 4)) for i in ids]

        box = _union(self.lo, self.hi, focus)
        hidden = others[~np.isin(others, contacts)] if contacts else others
        report = dict(objects=ranges(focus), touching=ranges(contacts), bounds=_bounds_dict(box),
                      touching_bounds=_bounds_dict(_union(self.lo, self.hi, contacts)),
                      missing=missing, hidden=len(hidden), include_touching=touching, tolerance_m=.01)
        return hidden, report, box

    def plan(self, params, samples=None):
        if samples is not None:
            self.hollow(samples)
        content = self.content
        if len(self.shells):
            content = content[~np.isin(content, self.shells)]
        hidden, report = self.shells, None
        if params.get('focus_objects'):
            omitted, report, box = self.focus(content, params['focus_objects'],
                                              bool(params.get('include_touching', True)))
            hidden = np.concatenate((hidden, omitted))
        else:
            box = _union(self.lo, self.hi, content)
        self.label[hidden] = False
        roots = self.scene[self.roots[self.scene] == self.scene]
        roots = roots[(self.flags[roots] & HELPER) == 0]
        label_roots = np.zeros(len(self.uid), bool)
        label_roots[roots] = True
        self.label &= label_roots[self.roots]
        self.label_roots = roots
        return (self.uid[hidden].tobytes(), sorted(self.names[i] for i in self.shells),
                report, box)

    def project(self, camera, width, height):
        ids = np.flatnonzero(self.label)
        if not len(ids):
            return []
        # Compact the accumulator to the participating roots, in scene order.
        included = np.zeros(len(self.uid), bool)
        included[self.roots[ids]] = True
        rows = self.label_roots[included[self.label_roots]]
        slots = np.empty(len(self.uid), dtype=int)
        slots[rows] = np.arange(len(rows))
        low = np.full((len(rows), 2), np.inf)
        high = -low
        count = np.zeros(len(low), dtype=int)
        for start in range(0, len(ids), 8192):
            chunk = ids[start:start+8192]
            pixels, valid = _pixels(self.points[chunk], camera, width, height)
            roots = slots[self.roots[chunk]]
            np.add.at(count, roots, valid.sum(1))
            np.minimum.at(low, roots, np.where(valid[..., None], pixels, np.inf).min(1))
            np.maximum.at(high, roots, np.where(valid[..., None], pixels, -np.inf).max(1))
        visible = np.maximum(0, np.minimum(high, (width, height)) - np.maximum(low, 0))
        eligible = (count >= 2) & (visible[:, 0] * visible[:, 1] >= 1500)
        out = []
        for j in np.flatnonzero(eligible):
            i = rows[j]
            if self.names[i].startswith('_rv_'):
                continue
            x, y = map(int, low[j])
            right, bottom = map(int, high[j])
            out.append(dict(name=self.names[i], x=max(0, min((x+right)//2, width-1)),
                            y=max(0, min((y+bottom)//2, height-1)), w=right-x, h=bottom-y))
        out.sort(key=lambda o: -(o['w'] * o['h']))
        for number, obj in enumerate(out, 1):
            obj['n'] = number
        return out
