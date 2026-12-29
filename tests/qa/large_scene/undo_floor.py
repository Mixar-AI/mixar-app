# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-thread contiguous copy and equal comparison of a profiled memfile stream."""

import ctypes
from statistics import median
import sys
from time import perf_counter_ns


def measure(n):
    assert n > 0
    libc = ctypes.CDLL("msvcrt" if sys.platform == "win32" else None)
    compare = libc.memcmp
    compare.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t)
    a, b = (ctypes.create_string_buffer(n) for _ in range(2))
    ctypes.memset(a, 17, n)
    copy, equal = [], []
    for i in range(13):
        start = perf_counter_ns()
        ctypes.memmove(b, a, n)
        middle = perf_counter_ns()
        result = compare(a, b, n)
        end = perf_counter_ns()
        assert result == 0
        if i > 1:
            copy.append((middle - start) / 1e6)
            equal.append((end - middle) / 1e6)
    print("STREAM_MEDIAN_MS", dict(size=n, copy=median(copy), compare=median(equal),
                                   combined=median(x+y for x, y in zip(copy, equal))))


if __name__ == "__main__":
    measure(int(sys.argv[1]))
