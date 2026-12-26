/* SPDX-FileCopyrightText: 2023 Blender Authors
 * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* -------------------------------------------------------------------- */
/** \name Operator Function: As-String
 * \{ */

static PyObject *bpy_op_fn_as_string_impl(const char *opname,
                                          PyObject *kw,
                                          bool all_args,
                                          bool macro_args)
{
  wmOperatorType *ot;
  int error_val = 0;

  bContext *C = BPY_context_get();

  if (C == nullptr) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Context is None, cannot get the string representation of this object.");
    return nullptr;
  }

  ot = WM_operatortype_find(opname, true);

  if (ot == nullptr) {
    PyErr_Format(PyExc_AttributeError,
                 "_bpy.ops.as_string: operator \"%.200s\" "
                 "could not be found",
                 opname);
    return nullptr;
  }

  // ptr = WM_operator_properties_create(opname);
  /* Save another lookup */
  PointerRNA ptr = RNA_pointer_create_discrete(nullptr, ot->srna, nullptr);

  if (kw && PyDict_Size(kw)) {
    error_val = pyrna_pydict_to_props(
        &ptr, kw, false, "Converting py args to operator properties:");
  }

  std::string op_string;
  if (error_val == 0) {
    op_string = WM_operator_pystring_ex(C, nullptr, all_args, macro_args, ot, &ptr);
  }

  WM_operator_properties_free(&ptr);

  if (error_val == -1) {
    return nullptr;
  }

  return PyC_UnicodeFromStdStr(op_string);
}

static PyObject *bpy_op_fn_as_string(BPyOpFunction *self)
{
  return bpy_op_fn_as_string_impl(self->idname, nullptr, true, true);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Operator Function: Get RNA Type
 * \{ */

static PyObject *bpy_op_fn_get_rna_type_impl(const char *opname)
{
  wmOperatorType *ot = WM_operatortype_find(opname, true);
  if (ot == nullptr) {
    PyErr_Format(PyExc_KeyError, "get_rna_type(\"%s\") not found", opname);
    return nullptr;
  }

  PointerRNA ptr = RNA_pointer_create_discrete(nullptr, RNA_Struct, ot->srna);
  BPy_StructRNA *pyrna = reinterpret_cast<BPy_StructRNA *>(pyrna_struct_CreatePyObject(&ptr));
  return reinterpret_cast<PyObject *>(pyrna);
}

PyDoc_STRVAR(
    /* Wrap. */
    bpy_op_fn_get_rna_type_doc,
    ".. method:: get_rna_type()\n"
    "\n"
    "Get the RNA type definition for this operator.\n"
    "\n"
    ":return: RNA type object for introspection\n"
    ":rtype: :class:`bpy.types.Struct`\n");
static PyObject *bpy_op_fn_get_rna_type(BPyOpFunction *self, PyObject * /*args*/)
{
  return bpy_op_fn_get_rna_type_impl(self->idname);
}

PyObject *pyop_getrna_type(PyObject * /*self*/, PyObject *value)
{
  const char *opname = PyUnicode_AsUTF8(value);
  if (opname == nullptr) {
    PyErr_Format(PyExc_TypeError, "get_rna_type() expects a string argument");
    return nullptr;
  }
  return bpy_op_fn_get_rna_type_impl(opname);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Operator Function: Get BL-Options
 * \{ */

static PyObject *bpy_op_fn_get_bl_options_impl(const char *opname)
{
  wmOperatorType *ot = WM_operatortype_find(opname, true);
  if (ot == nullptr) {
    PyErr_Format(PyExc_KeyError, "get_bl_options(\"%s\") not found", opname);
    return nullptr;
  }
  return pyrna_enum_bitfield_as_set(rna_enum_operator_type_flag_items, ot->flag);
}

PyDoc_STRVAR(
    /* Wrap. */
    bpy_op_fn_get_bl_options_doc,
    "Set of option flags for this operator (e.g. 'REGISTER', 'UNDO').\n"
    "\n"
    ":type: set[str]\n");
static PyObject *bpy_op_fn_get_bl_options(BPyOpFunction *self, void * /*closure*/)
{
  return bpy_op_fn_get_bl_options_impl(self->idname);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Type Functions for #BPyOpFunction
 * \{ */

static void bpy_op_fn_dealloc(BPyOpFunction *self)
{
  Py_TYPE(self)->tp_free(reinterpret_cast<PyObject *>(self));
}

/**
 * Return a user-friendly string representation of the operator.
 */
static PyObject *bpy_op_fn_str(BPyOpFunction *self)
{
  char idname_py[OP_MAX_TYPENAME];
  WM_operator_py_idname(idname_py, self->idname);

  /* Extract module and function from idname_py. */
  const char *dot_pos = strchr(idname_py, '.');
  if (!dot_pos) {
    return PyUnicode_FromFormat(
        "<function bpy.ops.%s at %p>", idname_py, static_cast<void *>(self));
  }

  size_t op_mod_str_len = dot_pos - idname_py;
  char op_mod_str[OP_MAX_TYPENAME];
  char op_fn_str[OP_MAX_TYPENAME];

  /* Copy with bounds checking. */
  if (op_mod_str_len >= sizeof(op_mod_str)) {
    /* Truncate if necessary. */
    op_mod_str_len = sizeof(op_mod_str) - 1;
  }
  memcpy(op_mod_str, idname_py, op_mod_str_len);
  op_mod_str[op_mod_str_len] = '\0';
  STRNCPY(op_fn_str, dot_pos + 1);

  return PyUnicode_FromFormat(
      "<function bpy.ops.%s.%s at %p>", op_mod_str, op_fn_str, static_cast<void *>(self));
}

/**
 * Return a string representation of the operator for debugging.
 */
static PyObject *bpy_op_fn_repr(BPyOpFunction *self)
{
  /* Use the same format as the original Python implementation */
  PyObject *result = bpy_op_fn_as_string(self);
  if (!result) {
    /* Fallback to simple string if bpy_op_fn_as_string fails. */
    PyErr_Clear();
    char idname_py[OP_MAX_TYPENAME];
    WM_operator_py_idname(idname_py, self->idname);
    return PyUnicode_FromFormat("<bpy.ops.%s function>", idname_py);
  }

  return result;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Methods for #BPyOpFunctionType
 * \{ */

PyDoc_STRVAR(
    /* Wrap. */
    bpy_op_fn_idname_doc,
    ".. method:: idname()\n"
    "\n"
    ":return: Return the Blender-format operator idname (e.g., 'OBJECT_OT_select_all').\n"
    ":rtype: str\n");
static PyObject *bpy_op_fn_idname(BPyOpFunction *self, PyObject * /*args*/)
{
  return PyUnicode_FromString(self->idname);
}

PyDoc_STRVAR(
    /* Wrap. */
    bpy_op_fn_idname_py_doc,
    ".. method:: idname_py()\n"
    "\n"
    ":return: Return the Python-format operator idname (e.g., 'object.select_all').\n"
    ":rtype: str\n");
static PyObject *bpy_op_fn_idname_py(BPyOpFunction *self, PyObject * /*args*/)
{
  char idname_py[OP_MAX_TYPENAME];
  WM_operator_py_idname(idname_py, self->idname);
  return PyUnicode_FromString(idname_py);
}

static PyObject *bpy_op_fn_get_doc_impl(BPyOpFunction *self)
{
  /* Get operator signature using Blender format idname:
   * `_op_as_string(self.idname())` where `idname()` returns Blender format. */
  PyObject *sig_result = bpy_op_fn_as_string(self);

  if (!sig_result) {
    /* Fallback to simple string if `bpy_op_fn_as_string` fails. */
    PyErr_Clear();
    char idname_py[OP_MAX_TYPENAME];
    WM_operator_py_idname(idname_py, self->idname);
    return PyUnicode_FromFormat("bpy.ops.%s(...)", idname_py);
  }

  /* Get RNA type and description using Blender format idname. */
  PyObject *rna_type = bpy_op_fn_get_rna_type(self, nullptr);

  if (!rna_type) {
    PyErr_Clear();
    return sig_result; /* Return just signature on failure. */
  }

  /* Get description attribute from RNA type. */
  PyObject *description = PyObject_GetAttrString(rna_type, "description");
  Py_DECREF(rna_type);

  if (!description) {
    PyErr_Clear();
    return sig_result; /* Return just signature on failure. */
  }

  /* Combine signature and description with newline. */
  PyObject *combined = PyUnicode_FromFormat("%U\n%U", sig_result, description);
  Py_DECREF(sig_result);
  Py_DECREF(description);

  if (!combined) {
    char idname_py[OP_MAX_TYPENAME];
    WM_operator_py_idname(idname_py, self->idname);
    return PyUnicode_FromFormat("bpy.ops.%s(...)", idname_py);
  }

  return combined;
}

/** Method definitions for BPyOpFunction. */
static PyMethodDef bpy_op_fn_methods[] = {
    {"poll", reinterpret_cast<PyCFunction>(bpy_op_fn_poll), METH_VARARGS, bpy_op_fn_poll_doc},
    {"get_rna_type",
     reinterpret_cast<PyCFunction>(bpy_op_fn_get_rna_type),
     METH_NOARGS,
     bpy_op_fn_get_rna_type_doc},
    {"idname", reinterpret_cast<PyCFunction>(bpy_op_fn_idname), METH_NOARGS, bpy_op_fn_idname_doc},
    {"idname_py",
     reinterpret_cast<PyCFunction>(bpy_op_fn_idname_py),
     METH_NOARGS,
     bpy_op_fn_idname_py_doc},
    {nullptr, nullptr, 0, nullptr}};

/** \} */

/* -------------------------------------------------------------------- */
/** \name Get/Set for #BPyOpFunctionType
 * \{ */

static PyObject *bpy_op_fn_get_doc(BPyOpFunction *self, void * /*closure*/)
{
  return bpy_op_fn_get_doc_impl(self);
}

static PyGetSetDef bpy_op_fn_getsetters[] = {
    {"bl_options",
     reinterpret_cast<getter>(bpy_op_fn_get_bl_options),
     nullptr,
     bpy_op_fn_get_bl_options_doc,
     nullptr},
    /* No docstring, as this is standard part of the Python spec. */
    {"__doc__", reinterpret_cast<getter>(bpy_op_fn_get_doc), nullptr, nullptr, nullptr},
    {nullptr, nullptr, nullptr, nullptr, nullptr}};

/** \} */

/* -------------------------------------------------------------------- */
/** \name Type Declaration #BPyOpFunctionType
 * \{ */

PyDoc_STRVAR(
    /* Wrap. */
    bpy_op_fn_doc,
    "BPyOpFunction(context='EXEC_DEFAULT', undo=False, **kwargs)\n"
    "\n"
    "   Execute the operator with the given parameters.\n"
    "\n"
    "   :param context: Execution context (optional)\n"
    "   :type context: str\n"
    "   :param undo: Force undo behavior (optional)\n"
    "   :type undo: bool\n"
    "   :param kwargs: Operator properties\n"
    "   :return: Set of completion status flags\n"
    "   :rtype: set[str]\n");
static PyTypeObject BPyOpFunctionType = {
    /*ob_base*/ PyVarObject_HEAD_INIT(nullptr, 0)
    /*tp_name*/ "BPyOpFunction",
    /*tp_basicsize*/ sizeof(BPyOpFunction),
    /*tp_itemsize*/ 0,
    /*tp_dealloc*/ reinterpret_cast<destructor>(bpy_op_fn_dealloc),
    /*tp_print*/ 0,
    /*tp_getattr*/ nullptr,
    /*tp_setattr*/ nullptr,
    /*tp_as_async*/ nullptr,
    /*tp_repr*/ reinterpret_cast<reprfunc>(bpy_op_fn_repr),
    /*tp_as_number*/ nullptr,
    /*tp_as_sequence*/ nullptr,
    /*tp_as_mapping*/ nullptr,
    /*tp_hash*/ nullptr,
    /*tp_call*/ reinterpret_cast<ternaryfunc>(bpy_op_fn_call),
    /*tp_str*/ reinterpret_cast<reprfunc>(bpy_op_fn_str),
    /*tp_getattro*/ PyObject_GenericGetAttr,
    /*tp_setattro*/ nullptr,
    /*tp_as_buffer*/ nullptr,
    /*tp_flags*/ Py_TPFLAGS_DEFAULT,
    /*tp_doc*/ bpy_op_fn_doc,
    /*tp_traverse*/ nullptr,
    /*tp_clear*/ nullptr,
    /*tp_richcompare*/ nullptr,
    /*tp_weaklistoffset*/ 0,
    /*tp_iter*/ nullptr,
    /*tp_iternext*/ nullptr,
    /*tp_methods*/ bpy_op_fn_methods,
    /*tp_members*/ nullptr,
    /*tp_getset*/ bpy_op_fn_getsetters,
    /*tp_base*/ nullptr,
    /*tp_dict*/ nullptr,
    /*tp_descr_get*/ nullptr,
    /*tp_descr_set*/ nullptr,
    /*tp_dictoffset*/ 0,
    /*tp_init*/ nullptr,
    /*tp_alloc*/ nullptr,
    /*tp_new*/ nullptr,
    /*tp_free*/ nullptr,
    /*tp_is_gc*/ nullptr,
    /*tp_bases*/ nullptr,
    /*tp_mro*/ nullptr,
    /*tp_cache*/ nullptr,
    /*tp_subclasses*/ nullptr,
    /*tp_weaklist*/ nullptr,
    /*tp_del*/ nullptr,
    /*tp_version_tag*/ 0,
    /*tp_finalize*/ nullptr,
    /*tp_vectorcall*/ nullptr,
};

/** \} */

/* -------------------------------------------------------------------- */
/** \name Public API
 * \{ */

int BPyOpFunction_InitTypes()
{
  if (PyType_Ready(&BPyOpFunctionType) < 0) {
    return -1;
  }
  return 0;
}

PyObject *pyop_create_function(PyObject * /*self*/, PyObject *args)
{
  const char *op_mod_str, *op_fn_str;

  if (!PyArg_ParseTuple(args,
                        "s" /* `module` */
                        "s" /* `operator` */
                        ":create_function",
                        &op_mod_str,
                        &op_fn_str))
  {
    return nullptr;
  }

  /* Validate operator name lengths before constructing strings. */
  size_t bl_len = strlen(op_mod_str) + 4 + strlen(op_fn_str) + 1; /* "_OT_" + null terminator */
  if (bl_len > OP_MAX_TYPENAME) {
    PyErr_Format(PyExc_ValueError, "Operator name too long: %s.%s", op_mod_str, op_fn_str);
    return nullptr;
  }

  /* Create a new #BPyOpFunction instance for direct operator execution. */
  BPyOpFunction *op_fn = static_cast<BPyOpFunction *> PyObject_New(BPyOpFunction,
                                                                   &BPyOpFunctionType);
  if (!op_fn) {
    return nullptr;
  }

  /* Construct the Blender `idname` (e.g., `OBJECT_OT_select_all`). */
  char op_mod_str_upper[OP_MAX_TYPENAME];
  STRNCPY(op_mod_str_upper, op_mod_str);
  BLI_str_toupper_ascii(op_mod_str_upper, sizeof(op_mod_str_upper));

  const size_t idname_len = SNPRINTF(op_fn->idname, "%s_OT_%s", op_mod_str_upper, op_fn_str);
  /* Prevented by the #OP_MAX_TYPENAME check. */
  BLI_assert(idname_len < sizeof(op_fn->idname));
  UNUSED_VARS_NDEBUG(idname_len);
  return reinterpret_cast<PyObject *>(op_fn);
}

/** \} */

}  // namespace blender
