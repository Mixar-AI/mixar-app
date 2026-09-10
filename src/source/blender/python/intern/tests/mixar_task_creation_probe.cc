/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "mixar_task_creation_probe.hh"
#include "BKE_mixar_task_lifetime.hh"
#include "BKE_mixar_node_lifetime.hh"
#include "BKE_node.hh"
#include "../bpy_rna.hh"
#include "RNA_prototypes.hh"
#include "BLI_threads.h"
#include "BLI_mixar_node_bindings.hh"
#include <chrono>
#include <condition_variable>
#include <mutex>

namespace {
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;
bool node_lifetimes() {
  using namespace blender::mixar::parallel;
  auto &registry = BKE_mixar_node_elements();
  PyObject *globals = PyDict_New();
  if (!globals) { return false; }
  auto execute = [&](const char *code) {
    PyObject *value = PyRun_String(code, Py_file_input, globals, globals);
    const bool ok = value != nullptr;
    Py_XDECREF(value);
    return ok;
  };
  auto pointer = [&](const char *name, StructRNA *type) -> void * {
    PyObject *value = PyDict_GetItemString(globals, name);
    const PointerRNA *ptr = value ? pyrna_struct_as_ptr(value, type) : nullptr;
    return ptr ? ptr->data : nullptr;
  };
  bool ok = execute(R"PY(
import bpy
mat = bpy.data.materials.new('__mixar_node_lifetime')
tree = mat.node_tree
tree.links.clear()
node = tree.nodes.new('ShaderNodeValue')
socket = node.outputs[0]
other = tree.nodes.new('ShaderNodeMath')
link = tree.links.new(socket, other.inputs[0])
alias = tree.links[0]
assert alias is not link
assert alias.as_pointer() == link.as_pointer()
cast = bpy.types.bpy_struct(link)
assert cast is not link and cast.as_pointer() == link.as_pointer()
bpy.types.bpy_struct.__init__(cast, link)
keep = tree.links.new(socket, other.inputs[1])
keep_alias = tree.links[1]
assert keep_alias is not keep and keep_alias.as_pointer() == keep.as_pointer()
try:
    bpy.types.bpy_struct.__init__(cast, keep)
except TypeError:
    pass
else:
    raise AssertionError('Existing wrapper identity changed')
assert cast.as_pointer() == link.as_pointer()
)PY");
  auto *id = static_cast<ID *>(ok ? pointer("mat", &RNA_Material) : nullptr);
  if (ok) {
    // Finalizer reentry during alias cleanup cannot start another native edit.
    {
      BPYTaskRNAInvalidationScope invalidating;
      ok = !execute("bpy.data.materials.new('__mixar_forbidden_invalidation')") &&
           PyErr_ExceptionMatches(PyExc_RuntimeError);
      PyErr_Clear();
    }
    ok = ok && execute("assert bpy.data.materials.get('__mixar_forbidden_invalidation') is None");
  }
  auto owner = id ? BKE_mixar_task_publish(*id) : NativeHandle{};
  NodeElementToken tree_token, node_token, socket_token, link_token;
  auto live_bindings = std::make_unique<NodeTreeBindings>(registry);
  if (ok && owner) {
    tree_token = live_bindings->bind_owned(pointer("tree", &RNA_NodeTree), owner.resource);
    node_token = registry.publish_owned(pointer("node", &RNA_Node), owner.resource, NodeElementKind::Node, tree_token);
    socket_token = registry.publish_owned(pointer("socket", &RNA_NodeSocket), owner.resource, NodeElementKind::Socket, node_token);
    link_token = registry.publish_owned(pointer("link", &RNA_NodeLink), owner.resource, NodeElementKind::Link, tree_token);
    ok = tree_token && node_token && socket_token && link_token;
  }
  else { ok = false; }
  if (ok) {
    // Both task owners refer to one real embedded tree. Draining either task
    // alone must preserve its peer; draining both reclaims all child metadata.
    {
      NodeTreeBindings peer(registry);
      ok = peer.bind_owned(pointer("tree", &RNA_NodeTree), owner.resource).value == tree_token.value;
      live_bindings.reset();
      ok = ok && registry.resolve_owned(socket_token, owner.resource, NodeElementKind::Socket);
    }
    ok = ok && !registry.resolve_owned(tree_token, owner.resource, NodeElementKind::Tree) &&
         !registry.resolve_owned(node_token, owner.resource, NodeElementKind::Node) &&
         !registry.resolve_owned(socket_token, owner.resource, NodeElementKind::Socket) &&
         !registry.resolve_owned(link_token, owner.resource, NodeElementKind::Link);
    const auto old_tree = tree_token;
    live_bindings = std::make_unique<NodeTreeBindings>(registry);
    tree_token = live_bindings->bind_owned(pointer("tree", &RNA_NodeTree), owner.resource);
    node_token = registry.publish_owned(pointer("node", &RNA_Node), owner.resource, NodeElementKind::Node, tree_token);
    socket_token = registry.publish_owned(pointer("socket", &RNA_NodeSocket), owner.resource, NodeElementKind::Socket, node_token);
    link_token = registry.publish_owned(pointer("link", &RNA_NodeLink), owner.resource, NodeElementKind::Link, tree_token);
    ok = ok && tree_token.value != old_tree.value && node_token && socket_token && link_token;
  }
  if (ok) {
    // Retain storage until all Main aliases have been invalidated. The worker
    // tokens alone cannot protect independently created Main RNA wrappers.
    PyObject *value = PyDict_GetItemString(globals, "link");
    const PointerRNA *ptr = pyrna_struct_as_ptr(value, &RNA_NodeLink);
    auto *link = ptr ? ptr->data_as<bNodeLink>() : nullptr;
    auto *tree = static_cast<bNodeTree *>(pointer("tree", &RNA_NodeTree));
    ok = link && tree && BPY_rna_invalidate_address(ptr->owner_id, link);
    if (ok) {
      blender::bke::node_remove_link(tree, *link);
      ok = !registry.resolve_owned(link_token, owner.resource, NodeElementKind::Link) &&
           execute(R"PY(
for stale in (link, alias, cast):
    try:
        stale.is_valid
    except ReferenceError:
        pass
    else:
        raise AssertionError('Retired link alias remained usable')
try:
    bpy.types.bpy_struct(alias)
except ReferenceError:
    pass
else:
    raise AssertionError('Invalid RNA pointer accepted by constructor')
assert keep.to_socket == other.inputs[1]
assert keep_alias.to_socket == other.inputs[1]
assert len(tree.links) == 1
print('MIXAR_RNA_LINK_ALIASES_INVALIDATED')
print('MIXAR_RNA_CONSTRUCTOR_ALIASES_INVALIDATED')
)PY");
    }
  }
  if (ok) {
    ok = execute("tree.nodes.remove(node)\nnode = tree.nodes.new('ShaderNodeValue')") &&
         !registry.resolve_owned(node_token, owner.resource, NodeElementKind::Node) &&
         !registry.resolve_owned(socket_token, owner.resource, NodeElementKind::Socket);
  }
  if (ok) {
    auto replacement = registry.publish_owned(pointer("node", &RNA_Node), owner.resource, NodeElementKind::Node, tree_token);
    ok = replacement && replacement.value != node_token.value &&
         execute("bpy.data.materials.remove(mat)") &&
         !registry.resolve_owned(tree_token, owner.resource, NodeElementKind::Tree) &&
         !registry.resolve_owned(replacement, owner.resource, NodeElementKind::Node);
  }
  if (ok) {
    ok = execute(R"PY(
tree = bpy.data.node_groups.new('__mixar_socket_lifetime', 'ShaderNodeTree')
item = tree.interface.new_socket(name='Amount', in_out='INPUT', socket_type='NodeSocketFloat')
node = tree.nodes.new('NodeGroupInput')
socket = node.outputs['Amount']
)PY");
    id = static_cast<ID *>(ok ? pointer("tree", &RNA_NodeTree) : nullptr);
    owner = id ? BKE_mixar_task_publish(*id) : NativeHandle{};
    if (ok && owner) {
      tree_token = registry.publish_owned(pointer("tree", &RNA_NodeTree), owner.resource, NodeElementKind::Tree);
      node_token = registry.publish_owned(pointer("node", &RNA_Node), owner.resource, NodeElementKind::Node, tree_token);
      socket_token = registry.publish_owned(pointer("socket", &RNA_NodeSocket), owner.resource, NodeElementKind::Socket, node_token);
      ok = socket_token && execute("tree.interface.remove(item)\nassert node.outputs.get('Amount') is None") &&
           !registry.resolve_owned(socket_token, owner.resource, NodeElementKind::Socket) &&
           registry.resolve_owned(node_token, owner.resource, NodeElementKind::Node);
    }
    else { ok = false; }
  }
  // Always remove our own fixture; preserve the useful error across cleanup.
  PyObject *error = PyErr_GetRaisedException();
  execute("m = bpy.data.materials.get('__mixar_node_lifetime')\nif m is not None: bpy.data.materials.remove(m)");
  execute("t = bpy.data.node_groups.get('__mixar_socket_lifetime')\nif t is not None: bpy.data.node_groups.remove(t)");
  if (error) { PyErr_SetRaisedException(error); }
  Py_DECREF(globals);
  if (!ok && !PyErr_Occurred()) { PyErr_SetString(PyExc_AssertionError, "Native node lifetime hooks did not invalidate retained tokens"); }
  return ok;
}
struct Checkpoint {
  std::mutex mutex;
  std::condition_variable changed;
  int arrived = 0;
  static bool enter(void *data) {
    auto &self = *static_cast<Checkpoint *>(data);
    std::unique_lock lock(self.mutex);
    ++self.arrived;
    self.changed.notify_all();
    return self.changed.wait_for(lock, 5s, [&] { return self.arrived == 10; });
  }
};
constexpr const char *program = R"PY(
import bpy, math, time
from mathutils import Matrix
from array import array
assert bpy.context.active_object is None
make_mesh = bpy.data.meshes.new
make_object = bpy.data.objects.new
link = bpy.context.scene.collection.objects.link
mesh = make_mesh(name='ParallelCreatedMesh')
obj = make_object('ParallelCreatedObject', object_data=mesh)
link(object=obj)
assert obj.data is mesh
vertices = [(x/31*2, y/31*2, math.sin(x/31*math.pi)*math.sin(y/31*math.pi)*0.5)
            for y in range(32) for x in range(32)]
faces = [(y*32+x, y*32+x+1, (y+1)*32+x+1, (y+1)*32+x)
         for y in range(31) for x in range(31)]
mesh.from_pydata(vertices, [], faces)
obj.location = (index%5*3, index//5*3, 0)
view = obj.location
view.z = index * 0.125
assert len(mesh.vertices) == 1024
values = array('f', [0]) * (1024*3)
mesh.vertices.foreach_get('co', values)
# All ten newly created roots reached native detachment before this returns.
started = time.thread_time()
checksum = sum(i*i for i in range(100000))
cpu_seconds = time.thread_time() - started
for _ in range(20):
    mesh.transform(Matrix.Translation((0.125, 0, 0)))
assert bpy.data.materials.get('__mixar_absent_creation_probe_material') is None
for action in (lambda: bpy.data.cameras, lambda: bpy.data.objects.remove(obj),
               lambda: make_object('bad', object_data=None),
               lambda: make_mesh(object()), lambda: link(mesh)):
    try:
        action()
    except (RuntimeError, TypeError):
        pass
    else:
        raise AssertionError('Unadmitted creation operation succeeded')
__result__ = (obj, mesh, view, checksum, cpu_seconds)
)PY";

PyObject *run(PyObject *scene, uint64_t epoch) {
  std::vector<BPYTaskScript> scripts(10);
  std::vector<PyObject *> bindings;
  Checkpoint checkpoint;
  for (int i = 0; i < 10; ++i) {
    auto &script = scripts[i];
    script.bindings = Py_BuildValue("{s:i}", "index", i);
    if (!script.bindings) {
      for (auto *value : bindings) {
        Py_DECREF(value);
      }
      return nullptr;
    }
    bindings.push_back(script.bindings);
    script.source = program;
    script.filename = "<mixar-created-" + std::to_string(i) + ">";
    script.epoch = epoch;
    script.scene = scene;
    script.active_object = Py_None;
    script.allow_creation = true;
    script.checkpoint = {Checkpoint::enter, &checkpoint};
  }
  PyObject *batch =
      BPY_task_scripts_run(scripts, {nullptr, Clock::now() + 20s});
  for (auto *value : bindings) {
    Py_DECREF(value);
  }
  return batch;
}
constexpr const char *verify = R"PY(
import bpy
from array import array
assert len(batch['tasks']) == 10
for i, row in enumerate(batch['tasks']):
    if row['error'] is not None:
        raise row['error']
    obj, mesh, view, checksum, cpu = row['result']
    assert row['created_ids'] == (mesh, obj)
    assert obj.data is mesh and obj.name in bpy.context.scene.objects
    assert tuple(obj.location) == (i%5*3, i//5*3, i*0.125)
    assert not view.is_valid
    assert checksum == sum(j*j for j in range(100000))
    assert len(mesh.vertices) == 1024 and len(mesh.polygons) == 961
    coords = array('f', [0]) * 3072
    mesh.vertices.foreach_get('co', coords)
    assert coords[0] == 2.5 and coords[1] == coords[2] == 0
    assert not mesh.validate(verbose=False)
)PY";
constexpr const char *cleanup = R"PY(
for row in batch['tasks']:
    for value in reversed(row['created_ids']):
        if isinstance(value, bpy.types.Object):
            bpy.data.objects.remove(value, do_unlink=True)
        elif isinstance(value, bpy.types.Mesh):
            bpy.data.meshes.remove(value)
)PY";
bool faults(const BPYTaskScript &prototype) {
  auto script = prototype;
  script.mesh = script.collection = nullptr;
  script.handle = {};
  script.additional_roots.clear();
  script.active_object = Py_None;
  script.selection = nullptr;
  script.allow_creation = true;
  script.checkpoint = {};
  PyObject *globals = PyDict_New();
  if (!globals) {
    return false;
  }
  script.bindings = globals;
  script.filename = "<mixar-creation-fault>";
  const char *programs[] = {
      "import bpy\nmesh = bpy.data.meshes.new('CreatedBeforeFailure')\n"
      "raise ValueError('after-native-creation')\n",
      "import bpy\nmesh = bpy.data.meshes.new('SuccessfulPeer')\n"
      "obj = bpy.data.objects.new('SuccessfulPeer', mesh)\n"
      "bpy.context.scene.collection.objects.link(obj)\n__result__ = obj\n",
  };
  std::vector<BPYTaskScript> scripts(2, script);
  for (int i = 0; i < 2; ++i) {
    scripts[i].source = programs[i];
  }
  bool valid = true;
  for (int phase = 0; valid && phase < 2; ++phase) {
    if (phase == 1) {
      scripts.resize(1);
      scripts[0].source = R"PY(
import bpy
created = [bpy.data.meshes.new('CreationLimit') for _ in range(64)]
for _ in range(2):
    try:
        bpy.data.meshes.new('MustNotExist')
    except RuntimeError:
        pass
    else:
        raise AssertionError('Creation limit was not enforced')
__result__ = created
)PY";
    }
    PyObject *batch =
        BPY_task_scripts_run(scripts, {nullptr, Clock::now() + 10s});
    if (!batch) {
      valid = false;
      break;
    }
    valid = PyDict_SetItemString(globals, "batch", batch) == 0;
    Py_DECREF(batch);
    const char *check = phase == 0 ? R"PY(
import bpy
failed, peer = batch['tasks']
assert isinstance(failed['error'], ValueError)
assert str(failed['error']) == 'after-native-creation'
assert len(failed['created_ids']) == 1
assert failed['created_ids'][0].name in bpy.data.meshes
assert peer['error'] is None and len(peer['created_ids']) == 2
obj = peer['result']
assert obj.data is peer['created_ids'][0] and obj is peer['created_ids'][1]
assert obj.name in bpy.context.scene.objects
)PY"
                                   : R"PY(
import bpy
row, = batch['tasks']
if row['error'] is not None:
    raise row['error']
assert len(row['created_ids']) == 64
assert tuple(row['result']) == row['created_ids']
assert all(mesh.name in bpy.data.meshes for mesh in row['created_ids'])
assert 'MustNotExist' not in bpy.data.meshes
)PY";
    PyObject *checked =
        valid ? PyRun_String(check, Py_file_input, globals, globals) : nullptr;
    valid = checked != nullptr;
    Py_XDECREF(checked);
    PyObject *error = PyErr_GetRaisedException();
    PyObject *removed = PyRun_String(cleanup, Py_file_input, globals, globals);
    valid &= removed != nullptr;
    Py_XDECREF(removed);
    if (error) {
      PyErr_SetRaisedException(error);
    }
    PyDict_DelItemString(globals, "batch");
  }
  Py_DECREF(globals);
  return valid;
}
} // namespace

PyObject *bpy_mixar_task_creation_probe(PyObject *, PyObject *scene) {
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "Creation diagnostic requires Main");
    return nullptr;
  }
  try {
    return run(scene, BKE_mixar_task_access_registry().snapshot().epoch);
  } catch (const std::bad_alloc &) {
    return PyErr_NoMemory();
  }
}
bool BPY_task_creation_probe(const BPYTaskScript &prototype) {
  PyObject *batch = run(prototype.scene, prototype.epoch);
  if (!batch) {
    return false;
  }
  PyObject *globals = Py_BuildValue("{s:O}", "batch", batch);
  Py_DECREF(batch);
  if (!globals) {
    return false;
  }
  PyObject *checked = PyRun_String(verify, Py_file_input, globals, globals);
  const bool valid = checked != nullptr;
  Py_XDECREF(checked);
  PyObject *error = PyErr_GetRaisedException();
  PyObject *removed = PyRun_String(cleanup, Py_file_input, globals, globals);
  const bool cleaned = removed != nullptr;
  Py_XDECREF(removed);
  if (error) {
    PyErr_SetRaisedException(error);
  }
  Py_DECREF(globals);
  return valid && cleaned && faults(prototype) && node_lifetimes();
}
