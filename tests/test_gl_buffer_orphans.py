# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src/source/blender'
GL = SRC / 'gpu/opengl'


def test_context_ownership_and_delete_counts(tmp_path):
    compiler = shutil.which('cl') or shutil.which('clang++') or shutil.which('g++')
    if not compiler:
        pytest.skip('No standalone C++ compiler')
    code = (GL / 'gl_context.cc').read_text()
    glue = code[code.index('namespace {\nstruct DeleteGLBuffers'):code.index('GLContext::GLContext(')]
    glue += code[code.index('GLContext *GLContext::current_buffer_context()'):
                 code.index('void GLContext::texture_free(')]
    (tmp_path / 'gl_buffer_entry_points.inc').write_text(glue)
    for stub in ('BLI_assert.hh', 'BLI_threads.hh', 'GPU_context.hh'):
        (tmp_path / stub).touch()
    draw = (SRC / 'draw/intern/draw_gpu_context.cc').read_text()
    wm = (SRC / 'windowmanager/intern/wm_draw.cc').read_text()
    idle = draw[draw.index('void DRW_mixar_gl_drain_idle('):draw.index('void DRW_gpu_context_create(')]
    idle += wm[wm.index('static void wm_gl_drain_buffers('):wm.index('\n#endif', wm.index('static void wm_gl_drain_buffers('))]
    (tmp_path / 'gl_idle_entry_points.inc').write_text(
        'bool GPU_mixar_gl_buffers_pending(GPUContext * = nullptr);\n' + idle)
    binary = tmp_path / 'orphans.exe'
    source = ROOT / 'tests/native/gl_buffer_orphans.cc'
    if Path(compiler).stem.lower() == 'cl':
        args = ['/nologo', '/EHsc', '/std:c++17', f'/I{SRC}', f'/I{tmp_path}',
                str(source), f'/Fe:{binary}']
    else:
        args = ['-std=c++17', '-pthread', '-I', str(SRC), '-I', str(tmp_path),
                str(source), '-o', str(binary)]
    subprocess.run([compiler, *args], cwd=tmp_path, check=True)
    subprocess.run([str(binary)], cwd=tmp_path, check=True, timeout=30)


def test_every_shared_buffer_has_its_own_creation_context():
    for file, names in [('vertex_buffer', ('vbo',)), ('index_buffer', ('ibo',)),
                        ('storage_buffer', ('ssbo', 'read_ssbo')), ('uniform_buffer', ('ubo',)),
                        ('texture', ('gl',))]:
        source = (GL / f'gl_{file}.cc').read_text()
        assert 'glGenBuffers(' not in source and 'glDeleteBuffers(' not in source
        for name in names:
            pair = f'{name}_id_, {name}_owner_'
            assert f'GLContext::buffer_create({pair});' in source
            assert f'GLContext::buffer_free({pair}' in source
    vertex = (GL / 'gl_vertex_buffer.cc').read_text()
    assert vertex.index('if (is_wrapper_)') < vertex.index('GLContext::buffer_free')
    storage = (GL / 'gl_storage_buffer.cc').read_text().split('~GLStorageBuf()', 1)[1].split('}')[0]
    assert 'read_ssbo_owner_, read_fence_' in storage
    assert 'glUnmap' not in storage and 'glDelete' not in storage


def test_non_drawing_owners_are_serviced_before_new_scene_draw():
    wm = (SRC / 'windowmanager/intern/wm_draw.cc').read_text()
    update = wm.split('void wm_draw_update(bContext *C)', 1)[1]
    assert update.index('GPU_context_main_lock()') < update.index('wm_gl_drain_buffers(wm)')
    assert update.index('wm_gl_drain_buffers(wm)') < update.index('Mixar_window_draw_skipped')
    drain = wm.split('static void wm_gl_drain_buffers', 1)[1].split('\n}', 1)[0]
    assert 'GPU_backend_get_type() != GPU_BACKEND_OPENGL' in drain
    assert 'GPU_mixar_gl_buffers_pending(ctx)' in drain
    assert 'wm_window_make_drawable(wm, saved)' in drain
    assert 'DRW_mixar_gl_drain_idle' in drain
    draw = (SRC / 'draw/intern/draw_gpu_context.cc').read_text()
    assert 'std::try_to_lock' in draw and '{viewport_context, preview_context}' in draw
    ctx = (GL / 'gl_context.cc').read_text()
    assert ctx.index('buffers.drain(context_id, true') < ctx.index('remove_context_id(context_id)')
    assert 'buffers.clear(glDeleteBuffers)' not in ctx
    assert 'gl_buffers.end_share_group(Context::context_counter.load())' in ctx
