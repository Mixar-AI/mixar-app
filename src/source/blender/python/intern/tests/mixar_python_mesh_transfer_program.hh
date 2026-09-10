/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

inline constexpr const char *mixar_python_mesh_transfer_program = R"PY(
from array import array
from time import thread_time
from math import sin, pi
from mathutils import Matrix
import bpy
def check_context():
    context = bpy.context
    assert context.scene is expected_scene
    assert context.active_object is expected_active and context.object is expected_active
    selected = context.selected_objects
    assert len(selected) == len(expected_selection)
    assert all(a is b for a, b in zip(selected, expected_selection))
    selected.clear()
    assert len(context.selected_objects) == len(expected_selection)
    editable = context.selected_editable_objects
    assert len(editable) == len(expected_selection)
    assert all(a is b for a, b in zip(editable, expected_selection))
    assert context.view_layer is not None and context.mode == 'OBJECT'
    assert context.window is None and context.area is None and context.region is None
    assert context.workspace is None and context.screen is None and context.window_manager is None
    assert context.__class__ is type(context)
    try:
        cached_override()
    except RuntimeError:
        pass
    else:
        raise AssertionError('Cached context override escaped task admission')
    for method in ('copy', 'temp_override', 'evaluated_depsgraph_get'):
        try:
            getattr(context, method)
        except RuntimeError:
            pass
        else:
            raise AssertionError('Context method escaped task admission')
def run(mesh, count, index, iterations, shared):
    for _ in range(20):
        check_context()
    assert context_dispatch_probe(mesh, expected_scene, expected_active, expected_selection, 0)
    for mode, exception, message in (
        (1, ValueError, 'context callback Python failure'),
        (2, RuntimeError, 'Context dispatch action failed'),
        (3, TimeoutError, 'Main dispatch timed out before execution'),
        (4, InterruptedError, 'Main dispatch cancelled before execution'),
    ):
        try:
            context_dispatch_probe(mesh, expected_scene, expected_active, expected_selection, mode)
        except exception as error:
            assert str(error) == message
        else:
            raise AssertionError('Context callback failure was lost')
        check_context()
    obj = bpy.context.active_object
    if obj is not None:
        assert obj.data is mesh and obj.name == expected_object_name
        assert obj.__class__ is type(obj)
        obj.location = (index * 0.02, index * 0.01, index * 0.06)
        obj.rotation_euler = [0, 0, index * 0.01]
        obj.scale = (0.92 + index * 0.01, 0.96 + index * 0.005, 1)
        class Unclassified:
            def __float__(self):
                raise AssertionError('Custom numeric conversion ran')
            def __iter__(self):
                raise AssertionError('Custom iteration ran')
        for value, exception in (
            ((0, 0), ValueError), ((0, 0, float('nan')), ValueError),
            ((0, float('inf'), 0), ValueError), ((0, 0, 1e100), ValueError),
            ((0, 0, True), TypeError), ((0, 0, Unclassified()), TypeError),
            (Unclassified(), TypeError),
        ):
            try:
                obj.location = value
            except exception:
                pass
            else:
                raise AssertionError('Invalid Object transform was admitted')
        for attribute in ('matrix_world',):
            try:
                getattr(obj, attribute)
            except RuntimeError:
                pass
            else:
                raise AssertionError('Mutable Object view escaped task admission')
        for attribute, value in (('data', mesh), ('name', 'must_not_change')):
            try:
                setattr(obj, attribute, value)
            except RuntimeError:
                pass
            else:
                raise AssertionError('Unsupported Object assignment was admitted')
        try:
            del obj.location
        except RuntimeError:
            pass
        else:
            raise AssertionError('Object property deletion was admitted')
    escaped_vector = None
    euler_verified = False
    if obj is not None and not shared:
        view = obj.location
        original = view.to_tuple()
        assert view.is_valid and type(view).__name__ == 'Vector'
        view.x = original[0] + 0.125
        view[1] = original[1] + 0.25
        observed = view.to_tuple()
        assert abs(observed[0] - original[0] - 0.125) < 1e-6
        assert abs(observed[1] - original[1] - 0.25) < 1e-6
        assert observed[2] == original[2]
        stale, fresh = obj.location, obj.location
        fresh.x = observed[0] + 0.125
        try:
            stale.x = observed[0] + 0.5
        except BlockingIOError:
            pass
        else:
            raise AssertionError('Stale vector write overwrote a newer value')
        assert abs(fresh.x - observed[0] - 0.125) < 1e-6
        try:
            fresh.x = float('inf')
        except ValueError:
            pass
        else:
            raise AssertionError('Nonfinite component reached RNA')
        assert abs(fresh.x - observed[0] - 0.125) < 1e-6
        original_scale = obj.scale.to_tuple()
        obj.scale *= 2.0
        scaled = obj.scale.to_tuple()
        assert all(abs(a - b * 2) < 1e-6 for a, b in zip(scaled, original_scale))
        obj.location = obj.scale
        assert obj.location.to_tuple() == scaled
        obj.scale = original_scale
        obj.location = original
        escaped_vector = obj.location
        assert escaped_vector.to_tuple() == original
        rotation = obj.rotation_euler
        original_rotation = rotation[:]
        for owned in (obj.location, obj.scale, rotation):
            try:
                memoryview(owned)
            except BufferError:
                pass
            else:
                raise AssertionError('Task-owned mathutils storage escaped as a buffer')
            with memoryview(owned.copy()) as copied:
                assert len(copied.tolist()) == 3
        assert type(rotation).__name__ == 'Euler' and rotation.is_valid
        assert rotation.order == 'XYZ'
        for order in ('XYZ', 'XZY', 'YXZ', 'YZX', 'ZXY', 'ZYX'):
            rotation.order = order
            assert obj.rotation_euler.order == order
            rotation.x = 0.125
            rotation[1] = 0.25
            rotation[2:3] = [0.375]
            assert rotation[:] == (0.125, 0.25, 0.375)
            rotation[1:1] = []
            assert rotation[:] == (0.125, 0.25, 0.375)
            rotation.rotate_axis('Z', 0.125)
            assert rotation.order == order
        stale, fresh = obj.rotation_euler, obj.rotation_euler
        fresh.order = 'XYZ'
        try:
            stale.order = 'XZY'
        except BlockingIOError:
            pass
        else:
            raise AssertionError('Stale Euler order overwrote a newer mode')
        assert obj.rotation_euler.order == 'XYZ'
        stale, fresh = obj.rotation_euler, obj.rotation_euler
        fresh.x = 0.75
        try:
            stale.order = 'ZYX'
        except BlockingIOError:
            pass
        else:
            raise AssertionError('Order setter overwrote newer angles')
        before = fresh[:]
        for remove in (lambda: delattr(fresh, 'order'), lambda: delattr(fresh, 'x'),
                       lambda: fresh.__delitem__(0),
                       lambda: fresh.__delitem__(slice(1, 2))):
            try:
                remove()
            except TypeError:
                pass
            else:
                raise AssertionError('Euler deletion was admitted')
        for mutate in (
            lambda: setattr(fresh, 'z', float('inf')),
            lambda: fresh.__setitem__(slice(1, 2), [float('nan')]),
        ):
            try:
                mutate()
            except ValueError:
                pass
            else:
                raise AssertionError('Invalid Euler callback write succeeded')
            assert fresh[:] == before
        class InterveningRotation:
            def __iter__(self):
                obj.rotation_euler = (0.5, 0.625, 0.75)
                return iter((0.0, 0.0, 0.0))
        try:
            fresh.make_compatible(InterveningRotation())
        except BlockingIOError:
            pass
        else:
            raise AssertionError('Euler method discarded its write-callback failure')
        assert fresh[:] == (0.5, 0.625, 0.75)
        fresh.order = ('XYZ', 'XZY', 'YXZ', 'YZX', 'ZXY', 'ZYX')[index % 6]
        obj.rotation_euler = original_rotation
        assert obj.rotation_euler[:] == original_rotation
        euler_verified = True
    collection = mesh.vertices
    assert type(collection).__name__ == 'bpy_prop_collection'
    allocated = len(collection) == 0
    allocation = collection.add
    if allocated:
        assert count == 64 * 64 * 3
        vertices = tuple((index % 5 * 3 + x / 63 * 2,
                          index // 5 * 3 + y / 63 * 2,
                          sin(pi * x / 63) * sin(pi * y / 63) * (0.35 + index * 0.03))
                         for y in range(64) for x in range(64))
        faces = tuple((y * 64 + x, y * 64 + x + 1,
                       (y + 1) * 64 + x + 1, (y + 1) * 64 + x)
                      for y in range(63) for x in range(63))
        for bad_vertices, bad_edges, bad_faces, exception in (
            (((0, 0, 'invalid'),), (), (), TypeError),
            (((float('inf'), 0, 0),), (), (), ValueError),
            (((0, 0, 0),), ((0, 0),), (), ValueError),
            (vertices, (), ((0, 1, 4096),), ValueError),
            (vertices, (), ((0, 1, 1),), ValueError),
        ):
            try:
                mesh.from_pydata(bad_vertices, bad_edges, bad_faces)
            except exception:
                pass
            else:
                raise AssertionError('Invalid topology was admitted')
            assert len(collection) == 0
        mesh.from_pydata(vertices, [], faces, shade_flat=False)
        try:
            mesh.from_pydata(vertices, (), faces)
        except ValueError:
            pass
        else:
            raise AssertionError('Duplicate topology creation was admitted')
    assert allocation(count=0) is None
    for bad_count, exception in (('invalid', TypeError), (-1, ValueError)):
        try:
            allocation(bad_count)
        except exception:
            pass
        else:
            raise AssertionError('Invalid vertex allocation was admitted')
    assert mesh.__class__ is type(mesh)
    assert collection.__class__ is type(collection) and bool(collection)
    assert len(collection) * 3 == count
    assert mesh.name == '__mixar_transfer_probe_' + str(0 if shared else index)
    setter, getter = collection.foreach_set, collection.foreach_get
    assert setter.__self__ is collection and getter.__self__ is collection
    for target, attribute in ((mesh, 'materials'), (collection, 'remove')):
        try:
            getattr(target, attribute)
        except RuntimeError:
            pass
        else:
            raise AssertionError('Unsupported RNA lookup escaped task admission')
    for target, attribute in ((mesh, 'name'), (collection, 'name'), (type(mesh), 'task_probe')):
        try:
            setattr(target, attribute, 'must_not_change')
        except RuntimeError:
            pass
        else:
            raise AssertionError('Unsupported RNA assignment escaped task admission')
    assert mesh.name == '__mixar_transfer_probe_' + str(0 if shared else index)
    started = thread_time()
    checksum = index + 1
    for step in range(iterations):
        checksum = (checksum * 1664525 + 1013904223 + step) & 0xffffffff
    python_cpu = thread_time() - started
    if shared:
        values = array('f', [float(index + 1)]) * count
        output = array('f', [0]) * count
        for iteration in range(40):
            mesh.vertices.foreach_set('co', values)
            mesh.vertices.foreach_get('co', output)
            # Any complete writer may win; a mixture is a torn snapshot.
            assert 1 <= output[0] <= 10
            assert all(value == output[0] for value in output)
            check_context()
        transform_barrier.wait(timeout=5)
        getter('co', output)
        base = output[0]
        assert all(value == base for value in output)
        own_matrix = Matrix.Translation((0.125, 0, 0))
        matrix_exchange[index] = (own_matrix, own_matrix.row, own_matrix.col)
        transform_barrier.wait(timeout=5)
        foreign_matrix, foreign_row, foreign_col = matrix_exchange[(index + 1) % 10]
        assert not foreign_matrix.is_valid
        for action in (lambda: foreign_matrix[0], foreign_matrix.zero,
                       lambda: mesh.transform(foreign_matrix), lambda: len(foreign_matrix),
                       lambda: foreign_matrix[:0], lambda: foreign_matrix.is_frozen,
                       lambda: len(foreign_row), lambda: foreign_col[:0],
                       lambda: tuple(foreign_row), lambda: foreign_col[-1]):
            try:
                action()
            except ReferenceError:
                pass
            else:
                raise AssertionError('Another live script accessed Matrix storage')
        transform_barrier.wait(timeout=5)
        assert own_matrix.is_valid and tuple(own_matrix.translation) == (0.125, 0, 0)
        mesh.transform(own_matrix)
        transform_barrier.wait(timeout=5)
        getter('co', output)
        assert all(value == base + (1.25 if i % 3 == 0 else 0)
                   for i, value in enumerate(output))
        if obj is not None and index < 3:
            # The first native transfer's ten-worker barrier guarantees all
            # initial whole-Object assignments have finished before this phase.
            component_view = obj.location
            component_view[index] = 101 + index
            escaped_vector = component_view
            rotation_view = obj.rotation_euler
            rotation_view[index] = (index + 1) * 0.125
        return {'shared_mesh': True, 'live_matrix_ownership_verified': True, 'index': index, 'values': count,
                'whole_snapshots': 40, 'native_transform_verified': True, 'ordinary_bpy_methods': True, 'worker_rna_lookup': True,
                'allocated_from_worker': allocated, 'task_context_verified': True, 'main_context_verified': True, 'object_access_verified': obj is not None, 'escaped_vector': escaped_vector, 'vector_view_verified': escaped_vector is not None, 'euler_view_verified': euler_verified}
    def write(values):
        setter('co', values)
    def read(size):
        output = array('f', [0]) * size
        getter('co', output)
        return output.tobytes()
    values = (list(array('f', (v for vertex in vertices for v in vertex))) if allocated
              else [float(index) + (i % 8) / 8 for i in range(count)])
    write(values)
    first = read(count)
    assert list(memoryview(first).cast('f')) == values
    buffer = array('f', values)
    buffer[0] += 0.005 if allocated else 0.5
    write(buffer)
    second = read(count)
    assert list(memoryview(second).cast('f')) == list(buffer)
    assert list(memoryview(first).cast('f')) == values
    for call, exception in (
        (lambda: write(buffer[:-1]), ValueError),
        (lambda: write(['not a number']), TypeError),
        (lambda: read(count - 1), ValueError),
        (lambda: getter('co', bytes(count * 4)), BufferError),
        (lambda: setter('normal', values), RuntimeError),
    ):
        try:
            call()
        except exception:
            pass
        else:
            raise AssertionError('Invalid transfer was admitted')
    assert read(count) == second
    transform = mesh.transform
    assert transform == mesh.transform
    identity = ((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1))
    class UnclassifiedMatrix:
        def __iter__(self):
            raise AssertionError('Custom matrix iteration ran')
        def __float__(self):
            raise AssertionError('Custom matrix scalar conversion ran')
    for call, exception in (
        (lambda: transform(), TypeError),
        (lambda: transform(identity, matrix=identity), TypeError),
        (lambda: transform(identity, shape_keys=True), TypeError),
        (lambda: transform(identity, unknown=False), TypeError),
        (lambda: transform(identity[:3]), ValueError),
        (lambda: transform((identity[0][:3], *identity[1:])), ValueError),
        (lambda: transform(((float('inf'), 0, 0, 0), *identity[1:])), ValueError),
        (lambda: transform(((True, 0, 0, 0), *identity[1:])), TypeError),
        (lambda: transform(UnclassifiedMatrix()), TypeError),
        (lambda: transform(((UnclassifiedMatrix(), 0, 0, 0), *identity[1:])), TypeError),
    ):
        try:
            call()
        except exception:
            pass
        else:
            raise AssertionError('Invalid mesh matrix was admitted')
        assert read(count) == second
    assert transform(matrix=identity, shape_keys=False) is None
    assert read(count) == second
    # Rotation, nonuniform scale and translation: detect transposed matrices.
    forward = ((0, -2, 0, 0.5), (1, 0, 0, 0.25), (0, 0, 0.5, 0.125), (0, 0, 0, 1))
    backward = ((0, 1, 0, -0.25), (-0.5, 0, 0, 0.25), (0, 0, 2, -0.25), (0, 0, 0, 1))
    transform(Matrix(forward))
    observed = memoryview(read(count)).cast('f')
    reference = array('f', (value for i in range(0, count, 3)
                            for value in (-2 * buffer[i + 1] + 0.5,
                                          buffer[i] + 0.25, 0.5 * buffer[i + 2] + 0.125)))
    assert all(abs(a - b) < 2e-6 for a, b in zip(observed, reference))
    transform(Matrix(backward), False)
    assert all(abs(a - b) < 2e-6 for a, b in zip(memoryview(read(count)).cast('f'), buffer))
    local = Matrix.Identity(3)
    stale_row = local[0]
    local.resize_4x4()
    try:
        stale_row.x
    except AttributeError:
        pass
    else:
        raise AssertionError('Resized Matrix row remained usable')
    local.translation = (0.25, 0.5, 0.75)
    local[0][0] = 2
    local.col[1][1] = 4
    local.row[2].z = 0.5
    product = local @ local.inverted()
    assert all(abs(product[i][j] - identity[i][j]) < 1e-6 for i in range(4) for j in range(4))
    local @= Matrix.Identity(4)
    local *= 2.0
    local *= 0.5
    frozen = local.copy().freeze()
    original_matrix = tuple(tuple(row) for row in frozen)
    for change in (lambda: frozen.__imul__(2.0), lambda: frozen.__imatmul__(Matrix.Identity(4)),
                   lambda: frozen.zero(), lambda: frozen.resize_4x4(),
                   lambda: setattr(frozen.translation, 'x', 3)):
        try:
            change()
        except (TypeError, ValueError):
            pass
        else:
            raise AssertionError('Frozen Matrix accepted a write')
        assert tuple(tuple(row) for row in frozen) == original_matrix
    for owned in (local, local.copy(), local[0], local.col[1], local.translation):
        assert owned.is_valid
        try:
            memoryview(owned)
        except BufferError:
            pass
        else:
            raise AssertionError('Matrix storage escaped as a raw buffer')
    try:
        transform(Matrix.Identity(3))
    except ValueError:
        pass
    else:
        raise AssertionError('Non-4x4 Matrix was admitted')
    transform(Matrix.Identity(4).freeze())
    # Keep the established exact saved reference; inverse arithmetic may round.
    write(buffer)
    assert read(count) == second
    for _ in range(20):
        check_context()
    return {'python_cpu_seconds': python_cpu, 'python_checksum': checksum,
            'python_iterations': iterations, 'native_transform_verified': True, 'local_matrix_verified': True, 'index': index, 'values': count, 'snapshot_preserved': True,
            'invalid_inputs_rejected': True, 'ordinary_bpy_methods': True,
            'worker_rna_lookup': True, 'allocated_from_worker': allocated,
            'surface_from_worker': allocated, 'checksum': sum(buffer), 'task_context_verified': True, 'main_context_verified': True, 'object_access_verified': obj is not None, 'escaped_vector': escaped_vector, 'vector_view_verified': escaped_vector is not None, 'euler_view_verified': euler_verified}
)PY";
