import csv
import gc
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks" / "tenstorrent"))
try:
    import accelerator
    import bursts
    import queue_sync
finally:
    sys.path.pop(0)


class AcceleratorProtocol(unittest.TestCase):
    def test_interleaving_and_restoration(self):
        original = os.sched_getaffinity(0)
        gc_state = gc.isenabled()
        events = []
        checks = []

        def run(arm):
            events.append(arm)
            return arm

        def check(arm, output):
            self.assertEqual(arm, output)
            checks.append(arm)

        graphs = {a: lambda a=a: run(a) for a in "AB"}
        result = accelerator.measure(graphs, lambda: None, check,
                                     core=min(original), pair=1, samples=3)
        self.assertEqual("".join(events[64:-2]), "BAABBA")
        self.assertEqual("".join(checks), "BABA")
        for arm in "AB":
            self.assertEqual(len(result[arm]), 3)
            for total, submit, sync, cpu in result[arm]:
                self.assertEqual(total, submit + sync)
        self.assertEqual(os.sched_getaffinity(0), original)
        self.assertEqual(gc.isenabled(), gc_state)

    def test_failure_restores_process(self):
        initial = os.sched_getaffinity(0)
        state = gc.isenabled()
        with self.assertRaisesRegex(RuntimeError, "parity"):
            accelerator.measure(dict(A=int, B=int), lambda: None,
                                lambda *_: (_ for _ in ()).throw(RuntimeError("parity")),
                                core=min(initial), pair=0)
        self.assertEqual(os.sched_getaffinity(0), initial)
        self.assertEqual(gc.isenabled(), state)

    def test_forecast_and_holdout(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "data.csv"
            rows = [[i, "AB" if i % 2 == 0 else "BA", f"a{i}", f"b{i}",
                     70000 + i % 3, 50000] for i in range(40)]

            def run():
                with path.open("w", newline="") as f:
                    writer = csv.writer(f)
                    writer.writerow("pair order a_run b_run a_ns b_ns".split())
                    writer.writerows(rows)
                return accelerator.replay(path)

            self.assertTrue(run()["passed"])
            rows[-1][-1] = 80000
            self.assertFalse(run()["passed"])
            rows[-1][2] = rows[0][2]
            with self.assertRaisesRegex(ValueError, "repeated"):
                run()

    def test_separate_workers_restores_after_failure(self):
        mapping = {i: i + 8 for i in range(4)}
        masks = {10000000 + i: {i // 2} for i in range(8)}
        original = masks.copy()
        with patch.object(Path, "is_dir", return_value=True), \
             patch.object(Path, "read_text", autospec=True,
                          side_effect=lambda p: next(f"{k},{v}" for k, v in mapping.items()
                                                     if f"/cpu{k}/" in str(p))), \
             patch.object(os, "sched_getaffinity",
                          side_effect=lambda tid: masks[tid] if tid else set(range(16))), \
             patch.object(os, "sched_setaffinity", side_effect=masks.__setitem__):
            with self.assertRaisesRegex(RuntimeError, "stop"):
                with accelerator.separate_workers(masks, mapping):
                    self.assertEqual(len(set.union(*masks.values())), 8)
                    raise RuntimeError("stop")
            self.assertEqual(masks, original)
            with self.assertRaises(ValueError):
                with accelerator.separate_workers(list(masks)[:-1], mapping):
                    self.fail("partial worker set accepted")

    def test_process_offset_cancels(self):
        def worker(offset):
            return {arm: [[t + offset, t, offset, t]] for arm, t in
                    (("A", 68000), ("B", 54000))}
        workers = [("one", worker(2000000)), ("two", worker(0))]
        result = accelerator.paired_summary(workers)
        self.assertEqual(result["median_us"], 14)
        self.assertEqual(result["mad_us"], 0)
        with self.assertRaises(ValueError):
            accelerator.paired_summary(workers + workers)
        workers[0][1]["A"].clear()
        with self.assertRaises(ValueError):
            accelerator.paired_summary(workers)

    def test_hardware_trials_fail_closed(self):
        directory = Path(accelerator.__file__).with_name("results")
        for suffix, count, scheduler in (("_shared", 4, "main-cpu7"), ("", 5, "main-cpu7-separated")):
            result = accelerator.replay(directory / f"accelerator{suffix}.csv", scheduler=scheduler)
            self.assertEqual(result["covered"], count)
            self.assertFalse(result["passed"])

    def test_queue_identification(self):
        snapshots = []
        for q in (0, 1, 1, 0):
            snapshots.extend([{11: 0, 12: 0, 13: 0},
                              {11: 256 * (1 - q), 12: 256 * q, 13: 300}])
        with patch.object(queue_sync, "_snapshot", side_effect=snapshots):
            self.assertEqual(queue_sync._readers(lambda q: None), [11, 12])
        for index in (1, 7):
            snapshots[index][13] = 0
        snapshots[3][13], snapshots[5][13] = 1393, 284
        with patch.object(queue_sync, "_snapshot", side_effect=snapshots):
            self.assertEqual(queue_sync._readers(lambda q: None), [11, 12])
        snapshots[3][13], snapshots[5][13] = 256, 256
        with patch.object(queue_sync, "_snapshot", side_effect=snapshots * 3):
            with self.assertRaisesRegex(RuntimeError, "unique"):
                queue_sync._readers(lambda q: None)

    def test_scoped_barrier_restores_on_error(self):
        calls = []
        masks = {11: {4, 6}, 12: {4, 6}}
        with patch.object(queue_sync, "_readers", return_value=[11, 12]), \
             patch.object(os, "sched_getaffinity", side_effect=masks.__getitem__), \
             patch.object(os, "sched_setaffinity", side_effect=masks.__setitem__):
            with self.assertRaisesRegex(RuntimeError, "check"):
                with queue_sync.queue_barrier(lambda *a: calls.append(a), "mesh",
                                              queue=0, reader_cpu=6) as barrier:
                    self.assertEqual(masks, {11: {6}, 12: {4, 6}})
                    barrier()
                    raise RuntimeError("check")
            self.assertEqual(calls, [("mesh",), ("mesh", 0), ("mesh",)])
            self.assertEqual(masks, {11: {4, 6}, 12: {4, 6}})

    def test_queue_trial_preserves_holdout_miss(self):
        directory = Path(accelerator.__file__).with_name("results")
        result = accelerator.replay(directory / "accelerator_cq0.csv", scheduler="main7-reader6-cq0")
        self.assertEqual(result["covered"], 5)
        self.assertFalse(result["passed"])
        self.assertAlmostEqual(result["low_us"] - min(result["held_out_us"]), 0.531)
        with (directory / "sync_cq0.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([int(r["run"]) for r in rows], list(range(80)))
        self.assertEqual(sum(int(r["n"]) for r in rows), 48160)
        self.assertEqual(sum(int(r["sync_ge_1ms"]) for r in rows), 2)
        self.assertTrue(all(int(r["idle_slices"]) == 0 for r in rows))

    def test_helper_placement_preserves_bound_threads_and_restores(self):
        masks = {1: {4, 5, 6, 7}, 2: {6}, 3: {4, 7}, 4: {5, 12, 15}}
        original = masks.copy()
        with patch.object(Path, "iterdir", return_value=[Path(str(t)) for t in masks]), \
             patch.object(queue_sync.threading, "get_native_id", return_value=1), \
             patch.object(os, "sched_getaffinity", side_effect=masks.__getitem__), \
             patch.object(os, "sched_setaffinity", side_effect=masks.__setitem__):
            with self.assertRaisesRegex(RuntimeError, "abort"):
                with queue_sync.helper_placement({4, 5, 12, 13}):
                    self.assertEqual(masks, {1: {4, 5, 6, 7}, 2: {6}, 3: {4}, 4: {5, 12}})
                    raise RuntimeError("abort")
            self.assertEqual(masks, original)
            with self.assertRaisesRegex(RuntimeError, "no allowed"):
                with queue_sync.helper_placement({4}):
                    self.fail("accepted an impossible placement")
            self.assertEqual(masks, original)

    def test_isolated_trial_keeps_both_misses(self):
        directory = Path(accelerator.__file__).with_name("results")
        result = accelerator.replay(directory / "accelerator_isolated.csv",
                                    scheduler="main7-reader6-cq0-isolated")
        self.assertEqual(result["covered"], 4)
        self.assertFalse(result["passed"])
        self.assertLess(min(result["held_out_us"]), result["low_us"])
        self.assertGreater(max(result["held_out_us"]), result["high_us"])
        with (directory / "dispatch_isolated.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 80)
        self.assertEqual(sum(int(row["calls"]) for row in rows), 48160)
        self.assertTrue(all(row["active_helper_observed_on_cpu15"] == "0" for row in rows))

    def test_joint_coverage_does_not_override_timing_failure(self):
        directory = Path(accelerator.__file__).with_name("results")
        result = accelerator.replay(directory / "accelerator_joint.csv",
                                    scheduler="main7-reader6-cq0-isolated", joint=True)
        self.assertEqual(result["calibration_rank"], 59)
        self.assertEqual(result["covered"], 6)
        self.assertEqual(result["pairs_over_limit"], [38])
        self.assertEqual(result["decision"], "abstain")
        self.assertLess(result["low_us"], 0)
        self.assertFalse(result["passed"])

    def test_event_barrier_issues_fresh_host_markers(self):
        from unittest.mock import Mock, call
        runtime = Mock()
        events = [object(), object()]
        runtime.record_event.side_effect = events
        sync = queue_sync.event_barrier(runtime, "mesh", queue=0)
        sync()
        sync()
        self.assertEqual(runtime.mock_calls, [
            call.record_event("mesh", 0), call.event_synchronize(events[0]),
            call.record_event("mesh", 0), call.event_synchronize(events[1])])
        with self.assertRaises(ValueError):
            queue_sync.event_barrier(runtime, "mesh", queue=True)

    def test_event_error_propagates(self):
        from unittest.mock import Mock
        runtime = Mock()
        runtime.event_synchronize.side_effect = RuntimeError("completion failed")
        sync = queue_sync.event_barrier(runtime, "mesh", queue=1)
        with self.assertRaisesRegex(RuntimeError, "completion failed"):
            sync()

    def test_sustained_stall_vetoes_successful_forecast(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sync_event.csv"
            rows = [[i, 0, "event", 602, 10000, 1100000] for i in range(140)]

            def check():
                with path.open("w", newline="") as stream:
                    writer = csv.writer(stream)
                    writer.writerow("run block method calls max_rolling32_ns max_sync_ns".split())
                    writer.writerows(rows)
                with patch.object(accelerator, "replay", return_value={"passed": True}):
                    return accelerator.replay_event(directory)

            self.assertTrue(check()["passed"])
            rows[77][4] = 900000
            self.assertFalse(check()["passed"])
            rows[77][4] = "nan"
            with self.assertRaises(ValueError):
                check()
            rows.pop()
            with self.assertRaises(ValueError):
                check()

    def test_pooled_polling_still_stalls(self):
        result = accelerator.replay_event(Path(accelerator.__file__).with_name("results"))
        self.assertEqual(result["covered"], 6)
        self.assertEqual(result["decision"], "faster")
        self.assertAlmostEqual(result["worst_rolling_sync_us"], 966.3385)
        self.assertFalse(result["passed"])

    def test_direct_passes_wait_check_but_abstains_on_interval(self):
        directory = Path(accelerator.__file__).with_name("results")
        result = accelerator.replay_event(directory, direct=True)
        self.assertAlmostEqual(result["worst_rolling_sync_us"], 17.168)
        self.assertEqual(result["covered"], 6)
        self.assertEqual(result["decision"], "abstain")
        self.assertLess(result["low_us"], 0)
        self.assertFalse(result["passed"])

    def test_bursts_keep_all_timed_calls_and_alternate_across_boundaries(self):
        for order in ("AB", "BA"):
            calls, pauses = [], []

            def sample(arm):
                calls.append(arm)
                return len(calls)

            data, edges = bursts.collect(sample, order, pause=pauses.append,
                                         observe=lambda: len(calls))
            self.assertEqual(pauses, [0.1] * 6)
            self.assertEqual(edges, [(94 * i, 94 * i + 86) for i in range(7)])
            for arm in order:
                self.assertEqual(len(data[arm]), 301)
                self.assertTrue(all(calls[i - 1] == arm for i in data[arm]))
            timed = sorted(data["A"] + data["B"])
            self.assertEqual(timed, [i for lo, hi in edges for i in range(lo + 1, hi + 1)])
            self.assertEqual("".join(calls[i - 1] for i in timed),
                             (order + order[::-1]) * 150 + order)

    def test_spaced_measurement_requires_complete_series(self):
        args = (dict(A=int, B=int), lambda: None, lambda *_: None)
        with self.assertRaisesRegex(ValueError, "301"):
            accelerator.measure(*args, core=0, pair=1, samples=43, spaced=True)
        with patch.object(bursts, "collect", wraps=bursts.collect) as collect:
            raw = accelerator.measure(*args, core=min(os.sched_getaffinity(0)),
                                      pair=0, spaced=True)
        collect.assert_called_once()
        self.assertEqual([len(raw[a]) for a in "AB"], [301, 301])

    def test_independent_spaced_trial(self):
        directory = Path(accelerator.__file__).with_name("results")
        result = accelerator.replay_event(directory, spaced=True)
        self.assertEqual(result["independent_pairs"], 59)
        self.assertEqual(result["excluded"], 0)
        self.assertAlmostEqual(result["low_us"], 12.714)
        self.assertAlmostEqual(result["high_us"], 13.976)
        self.assertAlmostEqual(result["worst_rolling_sync_us"], 14.994)
        self.assertEqual(result["covered"], 6)
        self.assertTrue(result["passed"])
