/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <Python.h>
#include "BLI_mixar_node_bindings.hh"
#include <atomic>
#include <array>
#include <memory>
#include <vector>

struct BPYTaskMaterialRoot;
struct StructRNA;
struct ID;
struct bNodeLink;
struct BPYTaskNodeValueActivity {
  std::atomic<uint64_t> reads{0}, writes{0};
  std::atomic<unsigned> writers{0}, peak_writers{0};
  std::atomic<uint64_t> removed_links{0}, link_calls{0}, freed_links{0};
  std::atomic<unsigned> link_writers{0}, peak_link_writers{0};
  bool append_result(PyObject *result) const;
};
enum class BPYTaskNodeView { Tree, Nodes, Node, Inputs, Outputs, Socket, Links, Link, Method };
struct BPYTaskNodeRoot {
  PyObject *value = nullptr;
  const BPYTaskMaterialRoot *owner = nullptr;
  const BPYTaskNodeRoot *parent = nullptr;
  BPYTaskNodeView view;
  blender::mixar::parallel::NodeElementToken token;
  void *address = nullptr;
  StructRNA *rna_type = nullptr;
  const char *method = nullptr;
  int numeric_components = 0;
  int numeric_type = 0, numeric_subtype = 0;
  const void *numeric_socket_type = nullptr, *numeric_node_type = nullptr;
  mutable std::atomic<bool> numeric_dirty{false};
  mutable std::atomic<bool> graph_dirty{false};
  ~BPYTaskNodeRoot();
  /** Main only, inside a drained dispatcher barrier. Validate before RNA. */
  bool valid() const;
};
/** Main owns Python references and tree metadata through worker join. */
struct BPYTaskNodes {
  struct RetiredLink {
    bNodeLink *link;
    ID *rna_owner;
    const BPYTaskNodeRoot *tree;
  };
  // Declared before roots so their Python references drain before tree release.
  blender::mixar::parallel::NodeTreeBindings bindings;
  std::vector<std::unique_ptr<BPYTaskNodeRoot>> roots;
  // One worker writes inside its native lease; drained Main owns publication.
  std::array<RetiredLink, 2048> retired_links{};
  size_t retired_link_count = 0;
  std::shared_ptr<BPYTaskNodeValueActivity> activity =
      std::make_shared<BPYTaskNodeValueActivity>();
  BPYTaskNodes();
  ~BPYTaskNodes();
  PyObject *bind(PyObject *, BPYTaskNodeView, const BPYTaskMaterialRoot &,
                 const BPYTaskNodeRoot *parent = nullptr, const char *method = nullptr);
};
bool BPY_task_node_matches(PyObject *);
bool BPY_task_node_callable(PyObject *);
PyObject *BPY_task_node_tree(const BPYTaskMaterialRoot &);
PyObject *BPY_task_node_getattro(PyObject *, PyObject *);
int BPY_task_node_setattro(PyObject *, PyObject *, PyObject *);
PyObject *BPY_task_node_item(PyObject *, PyObject *);
Py_ssize_t BPY_task_node_length(PyObject *);
PyObject *BPY_task_node_iter(PyObject *);
PyObject *BPY_task_node_get(PyObject *, PyObject *);
PyObject *BPY_task_node_call(PyObject *, PyObject *const *, size_t, PyObject *);
PyObject *BPY_task_node_values(const BPYTaskNodeRoot &, PyObject *value);
bool BPY_task_node_values_publish(BPYTaskNodes &, uint64_t owner);
PyObject *BPY_task_node_links_remove(const BPYTaskNodeRoot &, const BPYTaskNodeRoot *);
bool BPY_task_node_links_drain(BPYTaskNodes &);
bool BPY_task_node_links_publish(BPYTaskNodes &, uint64_t owner);
