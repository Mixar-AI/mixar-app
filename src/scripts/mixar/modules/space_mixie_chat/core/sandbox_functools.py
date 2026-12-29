# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``functools.wraps`` and ``update_wrapper`` for sandboxed scripts.

The real ones are refused (``sandbox_denylist.DENIED_MODULE_ATTRS``): they read
every name in ``assigned`` and ``updated`` with the real getattr and write it
with the real setattr, so ``updated=("__globals__",)`` merges another module's
globals into the script's; they copy the whole ``__dict__``; and they leave the
wrapped function in ``__wrapped__``. An ordinary decorator needs none of that,
only the name and the docstring.
"""

# All that is ever copied. A caller cannot name another one.
COPIED = ("__module__", "__name__", "__qualname__", "__doc__")

_absent = object()


def script_functions() -> dict:
    """The replacements by name, reading and writing as the script itself may."""
    from .sandbox_builtins import get_safe_builtins

    safe = get_safe_builtins()
    read, write = safe["getattr"], safe["setattr"]

    def refuse_options(name, args, options):
        if args or options:
            raise TypeError(f"functools.{name} takes no assigned= or updated= in the sandbox: it copies the "
                            f"name, the docstring and the module")

    def update_wrapper(wrapper, wrapped, *args, **options):
        """Give ``wrapper`` the name, the docstring and the module of ``wrapped``."""
        refuse_options("update_wrapper", args, options)
        for name in COPIED:
            value = read(wrapped, name, _absent)
            # Text only: anything else would be an object the script did not have.
            if type(value) is str or (value is None and name == "__doc__"):
                write(wrapper, name, value)
        return wrapper

    def wraps(wrapped, *args, **options):
        """Decorator form of ``update_wrapper``."""
        refuse_options("wraps", args, options)
        return lambda wrapper: update_wrapper(wrapper, wrapped)

    return {"update_wrapper": update_wrapper, "wraps": wraps}
