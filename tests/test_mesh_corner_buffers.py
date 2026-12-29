# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run both extractors against the same packed inputs and Blender's shader bodies."""
import pytest

from test_outliner_delta import B, ROOT, U, function, run_cpp


def test_corner_buffers(tmp_path, monkeypatch):
    upstream = U / 'draw/intern'
    if not (upstream / 'shaders/draw_mesh_to_corner.bsl.hh').exists():
        pytest.skip('requires pinned Blender shader sources')
    monkeypatch.delenv('MIXAR_TEST_MESH_CORNER_CUTOFF', raising=False)
    shader = (upstream / 'shaders/draw_mesh_to_corner.bsl.hh').read_text()
    code = (ROOT / 'tests/native/mesh_corner_buffers.cc').read_text()
    overlay = B / 'draw/intern/mesh_extractors'
    code = code.replace('mixar_small_mesh.hh', (overlay / 'mixar_small_mesh.hh').as_posix())
    for name in ('gather_main', 'scatter_faces_main'):
        body = function(shader, 'void ' + name + '(')
        code = code.replace('// ' + name, body[body.index('\n{'):])
    funcs = []
    for suffix, name in [('attributes', 'copy_to_corners_gpu'), ('lnor', 'extract_normals'),
                         ('orco', 'extract_orco')]:
        file = f'extract_mesh_vbo_{suffix}.cc'
        original = (upstream / 'mesh_extractors' / file).read_text()
        current = (overlay / file).read_text()
        signature = ('template<typename GPUType>\n' if suffix == 'lnor' else '')
        signature += ('' if suffix == 'orco' else 'static ') + 'gpu::VertBufPtr ' + name + '('
        funcs.append(function(original, signature).replace(name, 'reference_' + name))
        funcs.append(function(current, signature))
        if suffix == 'lnor':
            # The converter (including split/custom normals) precedes the tested copy.
            assert original.split(signature)[0].split('namespace blender::draw {')[1] == \
                current.split(signature)[0].split('namespace blender::draw {')[1]
        if suffix == 'attributes':
            # Corner-domain data never enters the copy kernel.
            assert original.split('Convert BMesh attribute values')[1] == \
                current.split('Convert BMesh attribute values')[1]
    run_cpp(tmp_path, code.replace('// EXTRACTORS', '\n'.join(funcs)))
