# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Restricted module wrappers for sandboxed script execution.

These classes provide restricted versions of standard library modules
that are injected into the script execution namespace. Each wrapper
only exposes a safe subset of the original module's API, with
dangerous operations either blocked or restricted to the temp directory.

Blocked capabilities:
- os / pathlib: NOT exposed at all -- the real modules grant os.system,
  os.environ, Path.write_text, etc. (a full sandbox escape). A script that
  imports them is rejected by the restricted __import__ in executor.py.
- tempfile: NamedTemporaryFile, mkdtemp, and all creation functions
- base64: only b64encode and b64decode are allowed
- string: everything except Formatter -- string.Formatter().get_field()
  resolves "0.__class__.__base__.__subclasses__" against the REAL getattr and
  hands back the object, walking straight past the dunder guard
- open(): write mode restricted to temp directory only
- bpy: every ``_``-prefixed attribute of bpy and its submodules. The private
  helpers are plain functions with the real builtins and no denial of their
  own: bpy.utils._test_import(name, set()) returns the real module it imports.
"""

import builtins
import types

# Absolute: some suites load this file on its own, outside its package.
from mixar.modules.space_mixie_chat.core.sandbox_denylist import (
    DENIED_MODULE_ATTRS as _DENIED_ATTRS,
    is_behind_a_door,
)
from mixar.modules.space_mixie_chat.core.sandbox_urllib import (  # noqa: F401 - used from here
    RESTRICTED_URLLIB,
    RestrictedUrllib,
)

# ---------------------------------------------------------------------------
# Cross-package module leaks
# ---------------------------------------------------------------------------
#
# Denying `import os` is not enough: an *allowed* module can bind another
# module as an ordinary attribute, and a plain attribute name never trips the
# AST dunder guard. These all reached the real `os` with no dunder access at
# all, and the last one reaches `builtins.exec`:
#
#     random._os.system(...)                      # _os IS the os module
#     fractions.sys.modules['os']
#     statistics.sys.modules['os']
#     datetime.sys.modules['os']
#     collections._sys.modules['os']
#     re.enum.sys.modules['os']
#     fractions.sys.modules['builtins'].exec(...)
#
# Rather than denylisting those names (the next stdlib release adds more), a
# module attribute is allowed only when it belongs to the SAME top-level
# package as the module the script was handed. So `collections.abc`,
# `numpy.linalg` and `mixar.modules.paint.*` keep working, while anything that
# crosses a package boundary -- `os`, `sys`, `ctypes`, `builtins`, `codecs` --
# is refused at the first hop.
#
# The wrapped module is held in a closure, not on the instance: the proxy has
# `__slots__ = ()` so there is no attribute to read it back out of, and the
# closure itself is only reachable through `__closure__`/`__globals__`, which
# the AST validator blocks.

# Harmless, purely informational module dunders. Everything else -- including
# __dict__, __loader__, __spec__, __builtins__ and the path-leaking __file__ --
# is refused by the proxy.
_MODULE_INFO_DUNDERS = frozenset({"__name__", "__doc__", "__version__", "__all__"})

# Same-package children that are NOT safe, because they exist to reach outside
# Python. The cross-package rule below cannot see these: `numpy.ctypeslib` is
# genuinely part of numpy, but `numpy.ctypeslib.load_library(...)` RETURNS a
# live `ctypes.CDLL` -- a plain function return, no module hop and no dunder,
# so neither the module guard nor the AST guard sees it. Verified: it loads
# libc and calls into it from inside the sandbox.
_DENIED_SUBMODULES = frozenset({
    "numpy.ctypeslib",   # -> ctypes.CDLL
    "numpy.f2py",        # compiles and loads native extensions
    "numpy.distutils",   # build machinery: compilers, subprocesses
    "numpy.testing",     # pytest bootstrapping
    # File and pickle IO: numpy.load(allow_pickle=True) unpickles -> arbitrary
    # code; loadtxt/genfromtxt/DataSource also fetch URLs past RESTRICTED_URLLIB.
    # Refusing the modules closes the aliases the identity check below would
    # otherwise have to chase through every private implementation module.
    "numpy.lib.format",
    "numpy.lib.npyio",
    "numpy.lib._npyio_impl",
    "numpy.lib._datasource",
    "numpy.lib._format_impl",
    # The agent's add-on workspace writes, installs and enables add-ons (real
    # imports, real builtins). The agent reaches it only through the
    # addon_project RPC, whose commits the user approves -- never from a script.
    "mixar.modules.addon_project",
    # Its importer enables an add-on from any folder, so a script could run code
    # it had just written; only the entry point below is open.
    "mixar.modules.plugin_import",
    # The job features a restricted MCP connection's script may not submit
    # are held here while it runs; the script must not be able to lift them.
    "mixar.modules.common.job_queue.core.blocked_features",
    # Only the user presses a toast's button or approves a publish. These drive
    # the mouse for a connected app and can forget that they do. The game
    # engine's own modules are refused by ``sandbox_denylist.ONE_DOOR_PACKAGES``.
    "mixar.modules.common.ui_control",
    "mixar.modules.common.notifications.ui",
})

# Open inside a denied package: takes choices only, never a path or module name.
_OPEN_SUBMODULES = frozenset({"mixar.modules.plugin_import.core.agent_api"})


# The sandbox itself, and the executor that runs it. Their helpers work on the
# real objects (``_fetch`` below is a plain getattr), so none is a script's to
# import. A prefix: a new ``sandbox_*.py`` is refused from the start.
_OWN_MODULES = ("mixar.modules.space_mixie_chat.core.sandbox_",
                "mixar.modules.space_mixie_chat.core.executor")


def is_denied_module(name) -> bool:
    """True when ``name`` is a denied module or lives inside one."""
    if not isinstance(name, str):
        return False
    if is_behind_a_door(name) or name.startswith(_OWN_MODULES):
        return True
    denied, opened = (any(name == p or name.startswith(p + ".") for p in packages)
                      for packages in (_DENIED_SUBMODULES, _OPEN_SUBMODULES))
    return denied and not opened


# numpy functions refused by IDENTITY, so an alias under any path or name is
# caught (numpy 2.x moved them between numpy.lib.npyio, numpy.lib._npyio_impl,
# numpy._core.* and numpy.rec; identity does not care). Same risks as the
# modules above: pickle -> code, arbitrary file write, URL fetch.
_NUMPY_DENIED_PATHS = (
    "load", "save", "savez", "savez_compressed", "savetxt", "loadtxt",
    "genfromtxt", "fromfile", "fromregex", "memmap",
    "lib.npyio.DataSource", "lib.format.open_memmap", "lib.format.read_array",
    "lib.format.write_array", "rec.fromfile",
)
_numpy_denied: dict = {}


def _numpy_denied_ids() -> dict:
    """id -> dotted path of every denied numpy callable (built once, lazily:
    numpy is imported by the executor, not by this module)."""
    if _numpy_denied:
        return _numpy_denied
    import numpy

    for path in _NUMPY_DENIED_PATHS:
        obj = numpy
        for part in path.split("."):
            obj = getattr(obj, part, None)
            if obj is None:
                break
        if obj is not None:
            # The dict keeps the object alive, so its id cannot be reused.
            _numpy_denied[id(obj)] = ("numpy." + path, obj)
    try:
        from numpy._pytesttester import PytestTester
        _numpy_denied["tester_type"] = ("numpy.test", PytestTester)
    except ImportError:  # pragma: no cover - layout change
        pass
    return _numpy_denied


def _denied_numpy_value(value):
    """The dotted name of a denied numpy object, or None."""
    denied = _numpy_denied_ids()
    hit = denied.get(id(value))
    if hit is not None and hit[1] is value:
        return hit[0]
    tester = denied.get("tester_type")
    # numpy.test / numpy.<sub>.test run pytest, which imports and runs files.
    if tester is not None and isinstance(value, tester[1]):
        return tester[0]
    return None


_SAFE_MODULE_CACHE: dict = {}


def _fetch(module, attr):
    """``(value, "")``, or ``(None, why)`` when there is no such attribute.

    Python's own AttributeError carries the module it searched as ``.obj``,
    unwrapped, so the caller must raise a new one, outside any handler.
    """
    try:
        return getattr(module, attr), ""
    except AttributeError as exc:
        return None, str(exc) or f"no attribute {attr!r}"


def denied_attr_reason(module_name, attr) -> str:
    """The error text for a name in ``DENIED_MODULE_ATTRS``."""
    return f"{module_name}.{attr} is not available in the sandbox: it leads outside it."


def _script_copy(real):
    """A ``copy`` module for scripts: its writes go through the script's setattr.

    ``copy.copy(x)`` sets whatever names ``x.__reduce_ex__`` lists, with the real
    setattr, on whatever object it returns -- and a script can write that method.
    A bound method is not taken apart: its owner would stay in the memo.
    """
    from importlib.util import module_from_spec

    from mixar.modules.space_mixie_chat.core.sandbox_builtins import get_safe_builtins

    own = module_from_spec(real.__spec__)
    real.__spec__.loader.exec_module(own)
    own.setattr = get_safe_builtins()["setattr"]
    own._deepcopy_method = own._deepcopy_dispatch[types.MethodType] = own._deepcopy_atomic
    own.dispatch_table = dict(own.dispatch_table)  # copyreg's own dict, which the app's copies read
    return own


def safe_module(module, root: str = None):
    """Wrap ``module`` so it cannot hand out modules from other packages."""
    # A stand-in module (the test suite's mocked `bpy`/`mathutils`) may not
    # carry __name__. Fall back to an empty root, which allows no module
    # attribute at all -- the safe direction.
    name = getattr(module, "__name__", "") or ""
    if not isinstance(name, str):
        name = ""
    root = root or name.partition(".")[0]
    key = (id(module), root)
    cached = _SAFE_MODULE_CACHE.get(key)
    if cached is not None:
        return cached
    if name == "copy":
        module = _script_copy(module)
    own = {}  # names that a script gets our version of
    if name == "functools":
        from mixar.modules.space_mixie_chat.core.sandbox_functools import script_functions
        own = script_functions()

    prefix = (root + ".") if root else "\0"

    class _SandboxedModule:
        __slots__ = ()

        def __getattr__(self, attr):
            # `__slots__ = ()` means there is no instance dict, so a dunder
            # falls through to here and would forward to the module's own --
            # `json.__dict__['codecs']` walks straight back out, and
            # `__file__` leaks a local filesystem path. The AST guard already
            # blocks the escape dunders in scripts; refuse them here too so
            # the proxy is safe on its own, keeping only the informational
            # ones scripts legitimately read.
            if attr.startswith("__") and attr.endswith("__"):
                if attr not in _MODULE_INFO_DUNDERS:
                    raise AttributeError(
                        f"{name}.{attr} is not available in the sandbox."
                    )
            elif root == "bpy" and attr.startswith("_"):
                # bpy's private module helpers are plain functions with the
                # real builtins and no denial of their own: bpy.utils.
                # _test_import(name, set()) returns the real module it
                # imports; bpy.ops._op_create_function builds any operator
                # from a string.
                raise AttributeError(
                    f"{name}.{attr} is not available in the sandbox: private "
                    f"bpy helpers are not part of the sandboxed API."
                )
            if attr in own:
                return own[attr]
            if attr in _DENIED_ATTRS.get(name, ()):
                raise AttributeError(denied_attr_reason(name, attr))
            # Refuse by NAME, before the fetch. A denied child should never be
            # imported at all, and several of these are lazy attributes whose
            # import has side effects (numpy resolves numpy.ctypeslib through
            # a module-level __getattr__).
            if is_denied_module(f"{name}.{attr}"):
                raise AttributeError(
                    f"{name}.{attr} is not available in the sandbox: it "
                    f"bridges out of Python."
                )
            value, missing = _fetch(module, attr)
            if missing:
                raise AttributeError(missing, name=attr)
            if attr == "__all__" and name in _DENIED_ATTRS:
                # `from functools import *` asks for each: one refusal fails it.
                return [n for n in value if n in own or n not in _DENIED_ATTRS[name]]
            if root == "numpy":
                denied = _denied_numpy_value(value)
                if denied:
                    raise AttributeError(
                        f"{name}.{attr} is not available in the sandbox: "
                        f"{denied} reads or writes files outside it."
                    )
            if isinstance(value, types.ModuleType):
                child = getattr(value, "__name__", "")
                if is_denied_module(child):
                    # An alias under another attribute name.
                    raise AttributeError(
                        f"{name}.{attr} is not available in the sandbox: "
                        f"'{child}' bridges out of Python."
                    )
                if child == root or child.startswith(prefix):
                    return safe_module(value, root)
                raise AttributeError(
                    f"{name}.{attr} is not available in the sandbox: it is the "
                    f"'{child}' module, outside the '{root}' package."
                )
            return value

        def __dir__(self):
            return [
                a for a in dir(module)
                if not isinstance(getattr(module, a, None), types.ModuleType)
            ]

        def __repr__(self):
            return f"<sandboxed module {name!r}>"

    proxy = _SandboxedModule()
    _SAFE_MODULE_CACHE[key] = proxy
    return proxy


class RestrictedTempfile:
    """Restricted tempfile exposing only gettempdir()."""

    def __init__(self):
        import tempfile as _tf
        self._gettempdir = _tf.gettempdir

    def gettempdir(self) -> str:
        return self._gettempdir()

    def __getattr__(self, name):
        raise AttributeError(
            f"tempfile.{name} is not available in the sandbox. "
            f"Allowed: gettempdir"
        )


class RestrictedBase64:
    """Restricted base64 exposing only encode/decode."""

    def __init__(self):
        import base64 as _b64
        self.b64encode = _b64.b64encode
        self.b64decode = _b64.b64decode

    def __getattr__(self, name):
        raise AttributeError(
            f"base64.{name} is not available in the sandbox. "
            f"Allowed: b64encode, b64decode"
        )


class RestrictedString:
    """Restricted string module: constants + Template, but no Formatter.

    string.Formatter().get_field("0.__class__.__base__.__subclasses__", [x], {})
    performs the attribute walk in C with the real getattr and returns the
    OBJECT, not a rendered string -- a complete bypass of the sandbox's dunder
    guard. Nothing else in the module resolves attributes by name.
    """

    _ALLOWED = (
        "Template", "capwords", "ascii_letters", "ascii_lowercase",
        "ascii_uppercase", "digits", "hexdigits", "octdigits", "printable",
        "punctuation", "whitespace",
    )

    def __init__(self):
        import string as _string
        for _name in self._ALLOWED:
            setattr(self, _name, getattr(_string, _name))

    def __getattr__(self, name):
        raise AttributeError(
            f"string.{name} is not available in the sandbox. "
            f"Allowed: {', '.join(self._ALLOWED)}"
        )


def restricted_open(path, mode='r', buffering=-1, encoding=None, errors=None, newline=None):
    """Restricted open(): read-only by default, writes limited to temp directory.

    No ``opener`` (nor ``closefd``): it answers with any descriptor the app has
    open, whatever path was checked.
    """
    import os as _os
    import os.path as _osp
    import tempfile as _tf

    # Read once, into exact strs: the check below and the real open() must see
    # the same path and mode, whatever a script's own object says when asked.
    path = str.__str__(_os.fsdecode(path))
    mode = str.__str__(str(mode))
    is_write = any(c in mode for c in ('w', 'a', 'x', '+'))

    if is_write:
        real = _osp.realpath(path)
        # realpath the prefix too: on macOS /var is a symlink to /private/var, so a
        # realpath'd target never starts with the un-normalized gettempdir() -> blocked.
        temp_prefix = _osp.realpath(_tf.gettempdir())
        # Boundary, not bare prefix: startswith(temp_prefix) alone also admits
        # sibling directories that merely share the prefix (/tmp/foo vs /tmp/foobar).
        if not (real == temp_prefix or real.startswith(temp_prefix + _osp.sep)):
            raise PermissionError(
                f"open() with write mode is restricted to temp directory. "
                f"Cannot write to: {path}"
            )

    return builtins.open(path, mode, buffering, encoding, errors, newline)


# Singleton instances (created once at module load)
RESTRICTED_TEMPFILE = RestrictedTempfile()
RESTRICTED_BASE64 = RestrictedBase64()
RESTRICTED_STRING = RestrictedString()
