"""
Give memory back to the system after a program closes (leak fix 2026-12-07).

Leaving SSTV / COMM / Teletype left Atlas ~20 MB bigger each visit
(167 -> 277 MB after six visits, swap filling). Nothing kept the programs
alive: their objects sit in reference cycles until Python's slow
full collection gets round to them, and even then glibc kept the freed
heap for itself (one memory arena per thread, big arrays left in the heap
instead of their own mappings).

setup()   once at start, before threads: 2 malloc arenas, big blocks
          (256 KB+) always in their own mappings so freeing them returns
          them, heap trimmed when 1 MB+ is free at its top.
release() after a program returns: full collection, then hand freed
          heap pages back (malloc_trim).
Both do nothing where glibc isn't available (e.g. Windows).
"""
import ctypes
import ctypes.util
import gc

_M_TRIM_THRESHOLD = -1
_M_MMAP_THRESHOLD = -3
_M_ARENA_MAX = -8

_libc = None


def _lib():
    global _libc
    if _libc is None:
        try:
            _libc = ctypes.CDLL(ctypes.util.find_library('c') or 'libc.so.6')
            _libc.malloc_trim
            _libc.mallopt
        except Exception:
            _libc = False
    return _libc


def setup():
    lib = _lib()
    if not lib:
        return
    try:
        lib.mallopt(_M_ARENA_MAX, 2)
        lib.mallopt(_M_MMAP_THRESHOLD, 256 * 1024)
        lib.mallopt(_M_TRIM_THRESHOLD, 1024 * 1024)
    except Exception as e:
        print(f"[memory] setup failed: {e}")


def release():
    gc.collect()
    lib = _lib()
    if lib:
        try:
            lib.malloc_trim(0)
        except Exception:
            pass
