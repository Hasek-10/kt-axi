"""Timing protocol for a dedicated, synchronous four-chip TT-NN worker.

The caller owns the mesh, graph implementations, correctness checks and
exclusive access. Importing this module never touches a device.
"""
from contextlib import contextmanager
import csv
import gc
import os
import statistics
import time
from pathlib import Path

from kt_axi.api import forecast

if __package__:
    from . import bursts
else:
    import bursts


@contextmanager
def separate_workers(worker_ids, siblings):
    """Move the later thread of each pinned pair to an allowed SMT sibling.

    Pass only the eight live native thread IDs from a dedicated Metal worker.
    Keep them alive until the context exits. Never pass a service PID.
    """
    if len(siblings) != 4 or len(set(siblings) | set(siblings.values())) != 8:
        raise ValueError("need four distinct CPU pairs")
    groups = {core: [] for core in siblings}
    tasks = Path("/proc/self/task")
    allowed = os.sched_getaffinity(0)
    for tid in set(worker_ids):
        if not isinstance(tid, int) or tid == os.getpid() or not (tasks / str(tid)).is_dir():
            raise ValueError("expected a thread of this worker")
        mask = os.sched_getaffinity(tid)
        if len(mask) != 1 or next(iter(mask)) not in groups:
            raise ValueError("unexpected worker affinity")
        groups[next(iter(mask))].append(tid)
    for core, tids in groups.items():
        if len(tids) != 2 or siblings[core] not in allowed:
            raise ValueError("need two workers and an allowed sibling for each CPU")
        topology = Path(f"/sys/devices/system/cpu/cpu{core}/topology/thread_siblings_list")
        if topology.read_text().strip() != f"{core},{siblings[core]}":
            raise ValueError("unexpected SMT topology")
    moved = {}
    try:
        for core, tids in groups.items():
            tid = max(tids)
            os.sched_setaffinity(tid, {siblings[core]})
            moved[tid] = core
            if os.sched_getaffinity(tid) != {siblings[core]}:
                raise RuntimeError("worker affinity changed")
        yield
    finally:
        for tid, core in moved.items():
            try:
                os.sched_setaffinity(tid, {core})
            except ProcessLookupError:
                continue


def measure(graphs, synchronize, verify, *, core, pair, samples=301, spaced=False):
    """Run once per fresh process, after opening the mesh and loading inputs.

    graphs maps A and B to no-argument calls. verify(arm, output) must raise
    on failure. Return raw wall, dispatch, sync and thread CPU nanoseconds.
    Set spaced=True for seven time-separated bursts of 43 calls per graph.
    """
    if spaced and samples != 301:
        raise ValueError("spaced protocol requires 301 calls per graph")
    if set(graphs) != {"A", "B"} or samples < 1 or pair < 0:
        raise ValueError("invalid timing plan")
    previous = os.sched_getaffinity(0)
    if core not in previous:
        raise ValueError("choose an allowed CPU outside Metal worker cores")
    order = "AB" if pair % 2 == 0 else "BA"
    raw = {arm: [] for arm in order}
    gc_enabled = gc.isenabled()

    def observe(arm, check=False):
        run = graphs[arm]
        cpu = time.thread_time_ns()
        start = time.perf_counter_ns()
        output = run()
        dispatch = time.perf_counter_ns()
        synchronize()
        end = time.perf_counter_ns()
        elapsed = time.thread_time_ns() - cpu
        if check:
            verify(arm, output)
        return [end - start, dispatch - start, end - dispatch, elapsed]

    try:
        os.sched_setaffinity(0, {core})
        gc.disable()
        synchronize()
        for i in range(32):
            for arm in order:
                observe(arm, check=i == 31)
        if spaced:
            raw, _ = bursts.collect(observe, order)
        else:
            for i in range(samples):
                for arm in order if i % 2 == 0 else order[::-1]:
                    raw[arm].append(observe(arm))
        for arm in order:
            observe(arm, check=True)
        if os.sched_getaffinity(0) != {core}:
            raise RuntimeError("worker affinity changed")
        return raw
    finally:
        if gc_enabled:
            gc.enable()
        os.sched_setaffinity(0, previous)


def paired_summary(workers):
    """Descriptive within-process comparison, one difference per fresh worker.

    Keep both arms in the same scheduling environment. Do not feed these
    differences to the separate-process release gate.
    """
    savings = []
    seen = set()
    for run, raw in workers:
        if not run or run in seen:
            raise ValueError("missing or duplicate worker")
        seen.add(run)
        if set(raw) != {"A", "B"} or not raw["A"] or len(raw["A"]) != len(raw["B"]):
            raise ValueError("need balanced samples")
        for samples in raw.values():
            for wall, submit, sync, cpu in samples:
                if not all(type(v) is int and v >= 0 for v in (wall, submit, sync, cpu)):
                    raise ValueError("invalid timing")
                if wall == 0 or wall != submit + sync:
                    raise ValueError("invalid timing breakdown")
        a, b = (statistics.median(t[0] for t in raw[arm]) for arm in "AB")
        savings.append((a - b) / 1000)
    if len(savings) < 2:
        raise ValueError("need at least two workers")
    center = statistics.median(savings)
    return dict(workers=len(savings), median_us=center,
                mad_us=statistics.median(abs(x - center) for x in savings),
                min_us=min(savings), max_us=max(savings))


def replay(path, *, scheduler="main-cpu7-separated", joint=False):
    """Replay the fixed 5/29/6 marginal or 5/59/6 simultaneous protocol."""
    with Path(path).open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    split = 64 if joint else 34
    if len(rows) != split + 6:
        raise ValueError(f"expected {split + 6} pairs")
    savings = []
    over_limit = []
    seen = set()
    for i, row in enumerate(rows):
        if int(row["pair"]) != i or row["order"] != ("AB" if i % 2 == 0 else "BA"):
            raise ValueError("missing or reordered pair")
        for arm in "ab":
            run = row[arm + "_run"].strip()
            if not run or run in seen:
                raise ValueError("invalid or repeated process")
            seen.add(run)
        a, b = int(row["a_ns"]), int(row["b_ns"])
        if min(a, b) <= 0:
            raise ValueError("nonpositive process median")
        if max(a, b) >= 300_000:
            over_limit.append(i)
        savings.append((a - b) / 1000)
    pilot = statistics.median(savings[:5])
    context = dict(context="bh4-add-relu-interleaved-256", scheduler=scheduler, cold=False)
    calibration = [
        dict(**context, baseline_run=rows[i]["a_run"], candidate_run=rows[i]["b_run"],
             observed_us=savings[i], predicted_us=pilot)
        for i in range(5, split)
    ]
    result = forecast(pilot, calibration, horizon=6 if joint else 1, **context)
    held = savings[split:]
    covered = sum(result["low_us"] <= x <= result["high_us"] for x in held)
    result.update(pilot_us=pilot, held_out_us=held, covered=covered,
                  pairs_over_limit=over_limit,
                  passed=not over_limit and result["decision"] == "faster"
                  and min(held) > 0 and covered == 6)
    return result


def replay_event(results, *, direct=False, spaced=False):
    """Verify all independent process medians and rolling CQ0 waits."""
    results = Path(results)
    if spaced and direct:
        raise ValueError("select only one trial")
    method = "spaced" if spaced else "direct" if direct else "event"
    out = replay(results / f"accelerator_{method}.csv", scheduler=f"main7-reader6-cq0-{method}",
                 joint=True)
    with (results / f"sync_{method}.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != 140:
        raise ValueError("expected one synchronization summary per worker")
    worst = 0
    for i, row in enumerate(rows):
        wait = float(row["max_rolling32_ns"])
        if (int(row["run"]) != i or row["method"] != method
                or int(row["calls"]) != 602 or int(row["block"]) != 0
                or not 0 < wait <= int(row["max_sync_ns"])):
            raise ValueError("invalid synchronization summary")
        worst = max(worst, wait)
    out["worst_rolling_sync_us"] = worst / 1000
    out["passed"] = out["passed"] and worst < 900_000
    return out


if __name__ == "__main__":
    import json
    import sys

    results = Path(__file__).with_name("results")
    if sys.argv[1:] in (["--event"], ["--direct"], ["--spaced"]):
        result = replay_event(results, direct=sys.argv[1] == "--direct",
                              spaced=sys.argv[1] == "--spaced")
        print(json.dumps(result, indent=2))
        sys.exit(0 if result["passed"] else 1)
    trials = {
        ("--joint",): ("accelerator_joint.csv", "main7-reader6-cq0-isolated"),
        (): ("accelerator.csv", "main-cpu7-separated"),
        ("--shared",): ("accelerator_shared.csv", "main-cpu7"),
        ("--cq0",): ("accelerator_cq0.csv", "main7-reader6-cq0"),
        ("--isolated",): ("accelerator_isolated.csv", "main7-reader6-cq0-isolated"),
    }
    if tuple(sys.argv[1:]) not in trials:
        sys.exit("usage: accelerator.py [--shared | --cq0 | --isolated | --joint | --event | --direct | --spaced]")
    filename, scheduler = trials[tuple(sys.argv[1:])]
    result = replay(results / filename, scheduler=scheduler, joint=sys.argv[1:] == ["--joint"])
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["passed"] else 1)
