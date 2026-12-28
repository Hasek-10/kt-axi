"""Opt-in barriers for a dedicated, two-queue TT-NN benchmark process.

Only use this for graphs known to submit all timed work to one queue.
The default measure() API continues to accept whole-mesh synchronization.
"""
import os
import threading
from contextlib import contextmanager
from pathlib import Path


def _snapshot():
    result = {}
    for task in Path("/proc/self/task").iterdir():
        tid = int(task.name)
        if tid == threading.get_native_id():
            continue
        try:
            if len(os.sched_getaffinity(tid)) > 1:
                result[tid] = int((task / "schedstat").read_text().split()[2])
        except (FileNotFoundError, ProcessLookupError):
            continue
    return result


def _probe(sync):
    # Reversing queue order distinguishes the readers from unrelated threads.
    blocks = []
    for queue in (0, 1, 1, 0):
        before = _snapshot()
        for _ in range(256):
            sync(queue)
        after = _snapshot()
        blocks.append({t: after[t] - before[t] for t in before.keys() & after.keys()})
    common = set.intersection(*(set(b) for b in blocks))
    found = []
    for queue in (0, 1):
        matches = []
        for tid in common:
            counts = [b[tid] for b in blocks]
            active = (counts[queue], counts[3 - queue])
            inactive = max(counts[1 - queue], counts[2 + queue])
            if all(240 <= n <= 272 for n in active) and inactive <= 4:
                matches.append(tid)
        if len(matches) != 1:
            return None
        found.append(matches[0])
    return found


def _readers(sync):
    for _ in range(3):
        readers = _probe(sync)
        if readers is not None:
            return readers
    raise RuntimeError("cannot identify unique completion readers")


@contextmanager
def queue_barrier(synchronize_device, mesh, *, queue, reader_cpu):
    """Yield a synchronous barrier for a single declared queue.

    Use after inputs are resident, before warmup. The caller must own the
    entire process and keep its mesh alive for the lifetime of this context.
    Synchronize both queues at the boundaries, outside measurements.
    """
    if type(queue) is not int or queue not in (0, 1):
        raise ValueError("expected queue 0 or 1")
    if type(reader_cpu) is not int or reader_cpu < 0:
        raise ValueError("expected a nonnegative logical CPU")
    synchronize_device(mesh)

    def sync(q):
        synchronize_device(mesh, q)

    tid = _readers(sync)[queue]
    previous = os.sched_getaffinity(tid)
    if reader_cpu not in previous or len(previous) == 1:
        raise RuntimeError("reader affinity unavailable")
    os.sched_setaffinity(tid, {reader_cpu})
    try:
        if os.sched_getaffinity(tid) != {reader_cpu}:
            raise RuntimeError("reader placement failed")
        try:
            yield lambda: sync(queue)
        finally:
            synchronize_device(mesh)
    finally:
        os.sched_setaffinity(tid, previous)


@contextmanager
def helper_placement(cpus):
    """Confine movable helpers of this dedicated Linux worker to selected CPUs.

    Enter after pinning the queue reader and before starting the measurement.
    The caller and already pinned threads keep their existing masks. Choose
    CPUs outside the submitter and reader physical cores, including SMT.
    Use a fresh process with a stable thread population for each trial.
    """
    cpus = set(cpus)
    if not cpus or any(type(cpu) is not int or cpu < 0 for cpu in cpus):
        raise ValueError("expected nonnegative helper CPU IDs")
    changed = {}
    try:
        for task in Path("/proc/self/task").iterdir():
            tid = int(task.name)
            if tid == threading.get_native_id():
                continue
            try:
                original = os.sched_getaffinity(tid)
                if len(original) == 1:
                    continue
                target = original & cpus
                if not target:
                    raise RuntimeError("no allowed CPU for helper thread")
                os.sched_setaffinity(tid, target)
                changed[tid] = original
                if os.sched_getaffinity(tid) != target:
                    raise RuntimeError("helper placement failed")
            except ProcessLookupError:
                continue
        yield
    finally:
        for tid, original in changed.items():
            try:
                os.sched_setaffinity(tid, original)
            except ProcessLookupError:
                continue


def event_barrier(runtime, mesh, *, queue):
    """Make a polling barrier for a dedicated single-queue benchmark.

    Use only on fast-dispatch TT-NN builds where record_event issues a
    host-visible event over the whole mesh. The worker must be time-bounded
    by its supervisor. Keep whole-mesh drains at measurement boundaries.
    """
    if type(queue) is not int or queue not in (0, 1):
        raise ValueError("expected queue 0 or 1")
    record = runtime.record_event
    wait = runtime.event_synchronize

    def barrier():
        event = record(mesh, queue)
        wait(event)

    return barrier
