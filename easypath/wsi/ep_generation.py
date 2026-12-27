"""Bounded CPU scheduling for the desktop EP writer and its final file replay."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os


def available_cpus():
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        pass
    if os.name == "nt":
        import ctypes as c
        kernel = c.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = c.c_void_p
        mask, system = c.c_size_t(), c.c_size_t()
        affinity = kernel.GetProcessAffinityMask
        affinity.argtypes = (c.c_void_p, c.POINTER(c.c_size_t), c.POINTER(c.c_size_t))
        if affinity(kernel.GetCurrentProcess(), c.byref(mask), c.byref(system)):
            return mask.value.bit_count()
    return getattr(os, "process_cpu_count", os.cpu_count)() or 1


def generation_threads(parallel):
    if type(parallel) is not bool:
        raise ValueError("Parallel generate must be a boolean.")
    usable = max(1, available_cpus() - 6)
    return usable if parallel else min(2, usable)


@contextmanager
def ordered_tiles(lanes, process, commit, check):
    """Only the owner touches files, progress, cancellation callbacks and receipts."""
    if lanes == 1:
        def inline(*args):
            check()
            commit(process(*args))
        yield inline
        return

    def start_lane():
        from .ep_codec import _decode_context
        # Dedicated workers already have a slot. Never consume an extra codec thread.
        _decode_context.writer_lane = True

    pending = deque()
    with ThreadPoolExecutor(lanes, thread_name_prefix="ep-build", initializer=start_lane) as pool:
        def finish():
            result = pending.popleft().result()
            check()
            commit(result)

        def submit(*args):
            check()
            if len(pending) >= lanes:
                finish()
            pending.append(pool.submit(process, *args))

        try:
            yield submit
            while pending:
                finish()
        finally:
            for task in pending:
                task.cancel()
