# Four-chip Blackhole validation

This benchmark asks how much warm synchronous call time can be saved by removing a redundant ReLU after addition. Both inputs contain nonnegative integers from 0 to 31, so both graphs must produce identical BF16 output. This is a microbenchmark. It cannot establish model-level speedups or Qwen latency.

## Compiler and dispatch

Forge TT-MLIR 0.9.0.dev20260223 lowered two 256 × 256 TTIR graphs for an offline Blackhole target. The EmitPy route failed verification. The TT-NN backend produced verified IR, and a small interpreter executed its add and ReLU dataflow through real TT-NN on four devices. This covered the two operations only. PJRT was outside the test.

The profiling worker checked the compiled artifact digest, used compiler source locations to map operations, and required the TT-NN device operation counter to advance exactly once per call. It recorded each ID using the previous counter shifted left ten bits and the physical chip ID, following Metal's encoding. This assumes a dedicated synchronous submitter and a single program per operation. Host observations after the call do not measure native enqueue time.

The raw Metal CSV confirmed all eight expected dispatches. Each had 550 paired kernel spans across 110 cores and five RISC lanes. All 4,400 selected spans joined to the correct operation. The selection excludes input transfers and firmware. Changing one host ID in a temporary copy made correlation fail. The original profiler data remains private.

## Host scheduling

The initial 28-process trial failed. Two baseline medians reached about 1,997 µs. Three of four holdouts fell within a nominal 90% interval that also included zero. The estimator abstained.

A separate crossover probe pinned the submitting thread to CPU 0, 7, 7 and 0 in sequence. The runtime had workers on CPUs 0–3. Each block measured 61 calls per graph after warmup.

| CPU | Add + ReLU median (µs) | Add median (µs) | Submitter run-queue wait per block (µs) |
|---|---:|---:|---:|
| 0 | 94.270 | 70.274 | 870.503 |
| 7 | 66.787 | 53.262 | 0 |
| 7 | 65.966 | 52.671 | 0 |
| 0 | 93.719 | 70.435 | 916.275 |

All four sampled device clocks read 1,350 MHz before and after each block. Separate profiled probes on CPUs 0 and 7 gave warm median kernel zone durations of 227 and 228 cycles for addition, and 305.5 and 306 cycles for ReLU. These are inclusive lane durations. The crossover establishes a host placement effect. It did not reproduce the two extreme process medians, whose precise cause remains unknown.

## Measurement protocol

Use [accelerator.py](accelerator.py) as a timing helper inside a dedicated worker. The caller supplies zero-argument graph functions, mesh synchronization and an exact output verifier that raises on mismatch. Select an allowed physical core away from runtime workers and their SMT siblings after opening the mesh. CPU 7 is specific to this host. The helper restores thread affinity and garbage collection on exit. It does not reserve devices or manage services.

Each fresh process runs both graphs in alternating order on replicated inputs, with a single submitting thread pinned to CPU 7. The timer covers dispatch through synchronization. It excludes input generation, mesh startup, verification and profiling. Each arm has 32 warmups and 301 timed calls. The worker checks all replicas at the end of warmup and again after timing. Only the preassigned arm contributes its median to the comparison. Execution order across processes reverses after every pair.

The first five pairs set the median forecast. The next 29 provide the 27th smallest absolute prediction error for a nominal 90% split-conformal interval. Six further pairs test the frozen interval. The protocol requires strictly positive bounds, six positive covered holdouts and every assigned median below 300 µs. No workers are discarded. Coverage depends on exchangeability. Six held-out observations cannot establish population coverage.

## Shared worker CPUs

The [first rerun](results/accelerator_shared.csv) kept the submitting thread on CPU 7. The eight pinned runtime threads still shared logical CPUs 0–3 in pairs. The 80 assigned process medians ranged from 52.560 to 88.139 µs. All 1,280 replica checks passed. The 14.648 µs pilot yielded a 10.360–18.936 µs interval, but only four of six holdouts were covered. One reversed direction. The offline release check rejected the result even though the calibration set alone indicated faster execution.

Among 48,160 calls across both arms, 347 took more than 1 ms. For 343 calls the synchronization step alone exceeded 1 ms. The slow calls had a median wall time of 1,997.518 µs and a median submitting-thread CPU time of 61.986 µs. The unsuccessful holdout with negative savings had a 49.384 µs median synchronization step on addition alone. The same process also slowed down on the two-op graph. Comparing the two arms within that process gives a positive saving, but replacing independent process measurements after observing the holdouts would invalidate the test.

## Separating worker threads

For the [second rerun](results/accelerator.csv), each dedicated process moved the higher thread ID in each pinned pair to the other logical CPU on the same physical core. The submitter remained on CPU 7. A short crossover of 601 samples per arm per block saw no synchronization over 1 ms in either placement. The longer independent run exposed variability that the short test missed. The optional separate_workers context is experimental and disabled by default.

All 1,280 replica checks passed. Assigned medians ranged from 52.951 to 77.118 µs. Synchronization exceeded 1 ms in 780 of 48,160 calls. All sampled device clocks read 1,350 MHz. The 14.268 µs forecast gave a 9.849–18.687 µs interval. Five of six holdouts landed inside. Pair 13 in calibration reversed direction and the estimator abstained. This configuration did not resolve synchronization stalls.

Run these from the repository root after installing the wheel. Each command reproduces an unsuccessful gate and returns exit code 1. Run numbers in the CSVs are anonymized process ordinals within a trial.

```sh
python3 benchmarks/tenstorrent/accelerator.py --shared
python3 benchmarks/tenstorrent/accelerator.py
```

## Reducing measurement variability

For exploratory comparisons, pass a sequence of (unique worker ID, raw timing dictionary from measure) tuples to paired_summary. Each fresh worker contributes one difference between its two arm medians. Common delays affect both graphs inside the same worker. In the second trial's reversed pair, the slower process took 88.960 and 77.118 µs for A and B, while the other took 66.707 and 53.292 µs. Subtracting B from one worker from A in the other produced −10.411 µs. Both within-worker savings were positive.

| Trial | Independent-arm MAD (µs) | Within-worker MAD (µs) | Within-worker median saving (µs) |
|---|---:|---:|---:|
| Shared | 0.8715 | 0.2955 | 13.7965 |
| Separated | 0.7715 | 0.2655 | 13.7510 |

MAD is the median absolute deviation of the savings. All 160 within-worker differences were positive. This post-hoc analysis reduces the effect of process offsets on comparison noise. It neither removes individual synchronization stalls nor replaces the predeclared independent calibration. The mechanism inside the synchronization wait remains unresolved.

## Queue-specific synchronization

The Blackhole benchmark opens two command queues. In the tested TT-Metal revision, calling Synchronize without a queue finishes each queue in turn. Each finish records an event for every device and waits on the completion reader. The data-copy thread pool and these completion readers are distinct. The relevant functions are Synchronize in tt_metal/distributed/distributed.cpp and FDMeshCommandQueue::finish_nolock in tt_metal/distributed/fd_mesh_command_queue.cpp.

Use this only in a dedicated two-queue worker where all measured graph operations run on CQ0. Keep whole-mesh barriers for unknown or cross-queue dependencies. A wait on the wrong queue can return before the measured work completes.

```python
from accelerator import measure
from queue_sync import queue_barrier

with queue_barrier(ttnn.synchronize_device, mesh, queue=0, reader_cpu=6) as sync:
    raw = measure(graphs, sync, verify, core=7, pair=pair_index)
```

The helper uses Linux per-thread scheduler counters. It alternates blocks of 256 empty barriers on queues 0, 1, 1 and 0 and requires a unique unbound thread that wakes for its own queue and stays quiet on the other. It refuses ambiguous results. CPU IDs 6 and 7 are specific to this test host. The context restores reader placement after draining both queues. Reader detection and the entry and exit barriers are outside timing.

### CQ0 results

Four crossover workers ran 401 calls per graph per block. With the completion reader unbound, the full-mesh wait took a median 25.715 µs and CQ0 alone took 13.967 µs. With reader zero pinned to CPU 6 the medians were 26.430 and 13.917 µs respectively. None of the short crossover blocks reproduced the millisecond waits. They establish the cost of the redundant barrier. They do not establish the cause of every late completion.

The [independent CQ0 trial](results/accelerator_cq0.csv) used the same two graphs, 5/29/6 split and preassigned arms. A discovery failure stopped the run before measuring pair 19. After tightening the reader check, the remaining 42 workers ran in a later idle window. The first 38 process records were retained byte for byte. The reader must wake 240–272 times in each active block and at most four times in each inactive block. All 80 timed workers recorded zero scheduling slices for reader one. All 1,280 replica checks passed. The [per-worker synchronization summary](results/sync_cq0.csv) lists both arms pooled over 602 calls per worker, with nanosecond timings and the preassigned arm.

| Barrier and placement | Median sync (µs) | P99 sync (µs) | Sync ≥1 ms | Sync 1.8–2.2 ms |
|---|---:|---:|---:|---:|
| Both queues, shared pool CPUs | 25.789 | 320.472 | 343 | 316 |
| Both queues, split pool CPUs | 25.759 | 1,951.402 | 780 | 729 |
| CQ0, reader on CPU 6 | 13.896 | 21.221 | 2 | 1 |

Each row contains 48,160 synchronizations. The rows are separate trials. The two remaining waits were 1.913 and 3.555 ms. The longer one occurred in a worker with 3.566 ms of cumulative reader scheduling delay. The shorter one remains unexplained. This is a workload-specific mitigation. It does not modify Metal or production scheduling.

The 13.466 µs pilot forecast yielded a 6.263–20.669 µs interval. All six holdouts were positive. Only five were inside. Pair 37 saved 5.732 µs. Its candidate median dispatch was 35.308 µs, versus 27.022–27.332 µs for the other five candidate holdouts. Its median synchronization was 14.097 µs. The remaining miss came from a slower dispatch phase. Run `python3 benchmarks/tenstorrent/accelerator.py --cq0` to replay the failed release criterion. Exit code 1 is expected.

## Host dispatch and SMT contention

The earlier CQ0 trial showed a slow group of processes with longer dispatch times throughout each 301-call block. Synchronization times looked ordinary. On this host CPU 7 and CPU 15 are two logical CPUs on the same core. Pinning the submitting thread to CPU 7 leaves CPU 15 available to other threads.

Six fresh diagnostic workers compared three placements for the movable helper threads of the same process. Each ran five blocks of 401 timed calls per graph. Odd workers reversed the roles of the default and isolated blocks around a deliberately shared middle block. The submitter stayed on CPU 7, the CQ0 completion reader on CPU 6 and the pinned Metal pools on their existing CPUs. The graphs and correctness checks stayed the same.

| Helper placement | Blocks | Add + ReLU dispatch range (µs) | Add dispatch range (µs) |
|---|---:|---:|---:|
| Default | 12 | 42.432–50.647 | 26.982–34.987 |
| Forced onto CPU 15 | 6 | 56.328–56.969 | 37.932–38.423 |
| Restricted to CPUs 4, 5, 12, 13 | 12 | 42.351–42.932 | 27.051–27.352 |

All three slow default blocks had a helper observed on CPU 15 at a block boundary with at least 1 ms of CPU time during the block. The other nine had none. Forcing contention reproduced the penalty in all six workers. Moving the helpers away restored the shorter dispatch times. The [crossover table](results/dispatch_crossover.csv) reports medians in nanoseconds. The CPU fields use snapshots at block boundaries. CPU time for threads ending on CPU 15 can include time those threads spent elsewhere.

For a dedicated worker with this topology, enter the helper context after identifying the reader. Use the host's actual SMT mapping when choosing CPUs. Pre-existing single-CPU masks are preserved. The helper context intersects each movable thread's allowed CPUs with the selected set and restores the original masks on exit. Use a stable set of threads. This does not reserve CPUs against other processes.

```python
from queue_sync import helper_placement, queue_barrier

with queue_barrier(ttnn.synchronize_device, mesh, queue=0, reader_cpu=6) as sync:
    with helper_placement({4, 5, 12, 13}):
        raw = measure(graphs, sync, verify, core=7, pair=pair_index)
```

### Independent trial with helper placement

The [80-worker trial](results/accelerator_isolated.csv) repeated the 5/29/6 protocol in a single maintenance window. Every block passed affinity checks at both boundaries. Each graph has 301 measured calls per worker. No measurement was discarded. All 1,280 replica checks passed and the device clocks sampled before and after each block read 1,350 MHz.

| Graph | Prior SD (µs) | Isolated SD (µs) | Isolated dispatch range (µs) |
|---|---:|---:|---:|
| Add + ReLU | 2.071 | 0.224 | 42.111–43.303 |
| Add | 1.761 | 0.138 | 26.971–27.583 |

SD is the sample standard deviation of 80 process medians per graph. Both arms in each worker contribute to this descriptive table. Only the preassigned arm contributes to calibration. The [dispatch summary](results/dispatch_isolated.csv) uses the same run order as the independent trial. P99 dispatch fell from 52.200 to 47.340 µs across all 48,160 calls. P99 end-to-end time rose from 71.758 to 76.417 µs. Two synchronizations exceeded 1 ms, and 27 whole calls exceeded 1 ms. Helper placement reduced dispatch variation without eliminating synchronization delays.

The pilot predicted 13.707 µs saved. All six held-out savings were positive, but only four were inside the nominal 90% interval of 13.004–14.410 µs. Pair 34 saved 12.685 µs and pair 39 saved 15.088 µs. The latter baseline had a median sync of 13.907 µs and median dispatch of 43.082 µs. The result fails the six-of-six release criterion. Run `python3 benchmarks/tenstorrent/accelerator.py --isolated` to reproduce the check. Exit code 1 is expected.

## Simultaneous coverage for six future pairs

The earlier trials used the radius for one future prediction and required six successful predictions. With 29 calibration errors the single-pair rank is 27. Under exchangeability without ties the probability of covering all six is C(32, 6) / C(35, 6), about 55.8%. Even the maximum error gives only 29/35, about 82.9%. A six-pair 90% request with those archives now returns insufficient calibration. The historical checks above retain their original settings.

The new trial uses the [simultaneous interval](../../ANALYSIS.md#simultaneous-prediction-intervals) with a horizon of six. It keeps the isolated scheduling policy, two compiled graph digests, four chips, nonnegative inputs, 32 warmups, 301 measurements, one preassigned arm in each process and alternating process order. It uses 70 fresh pairs.

1. Pairs 0–4 determine the median prediction.
2. Pairs 5–63 supply 59 absolute errors. The smallest eligible order statistic is 59. The coverage bound for all six is 59/65, about 90.8%, assuming exchangeable errors.
3. Freeze the interval and a checksum of the 128 worker records before measuring pairs 64–69.
4. Require all six held-out savings positive and within the frozen bounds, a consistent faster decision, assigned medians below 300 µs and exact output checks. Retain all observations.

The larger sample targets the original six-pair requirement directly. Independent processes alone cannot guarantee exchangeability. Shared host load or thermal drift may still affect coverage.

### Joint trial outcome

The [70 independent pairs](results/accelerator_joint.csv) came from 140 fresh processes in one window. The [per-process summary](results/dispatch_joint.csv) retains both graphs. All 2,240 replica checks passed. The 84,280 measured calls include every sample. The prediction and bounds were recorded after worker 128, before the first held-out worker. The final prefix matched its original SHA-256 checksum.

The frozen pilot predicted 13.476 µs saved. The six held-out savings were 13.425, 14.207, 14.367, 14.117, 14.016 and 13.425 µs. All six landed inside the interval of −940.197 to 967.149 µs. That interval is too wide to establish a direction. The estimator abstained and the release check failed.

Pair 38 explains the width. The baseline process measured 55.376 µs for add plus ReLU. The candidate process measured 995.573 µs for add alone, above the 300 µs limit. In that same candidate process both graphs slowed down. Of 301 calls per graph, 194 add plus ReLU waits and 195 add waits reached at least 900 µs. The median add wait was 965.194 µs. A counter of waits above 1 ms alone misses this behavior. All device clocks sampled at block boundaries were 1,350 MHz. The cause of this temporary synchronization delay is unknown.

Run `python3 benchmarks/tenstorrent/accelerator.py --joint` for the full replay. It reports the over-limit pair, retains its residual and exits 1. Do not use six covered holdouts alone as proof of a reliable speedup.

## Host-visible completion events

The earlier slow worker spent about 400 ms on 602 calls. Its submitter consumed about 30 ms of CPU time, and the completion reader consumed 2.6 ms with no recorded scheduling delay. Dispatch remained short. These observations locate the delay in the host synchronization path but do not establish which kernel wakeup or device event caused it.

The fast-dispatch build used here implements TT-NN record_event with enqueue_record_event_to_host. EventSynchronize polls the completed event ID on each device in the event range. The ordinary CQ finish path enqueues a similar event and then blocks the submitter on a condition variable until pending reads finish. For this dedicated benchmark, issue a new all-device marker on CQ0 after each graph and poll that exact marker. This avoids the submitter sleep and wakeup while retaining a real completion check.

```python
from queue_sync import event_barrier, helper_placement, queue_barrier

with queue_barrier(ttnn.synchronize_device, mesh, queue=0, reader_cpu=6):
    with helper_placement({4, 5, 12, 13}):
        sync = event_barrier(ttnn, mesh, queue=0)
        raw = measure(graphs, sync, verify, core=7, pair=pair_index)
```

Use a supervised, time-limited worker with a dedicated CPU and no unrelated outstanding reads. A failed device can leave the native poll spinning. Confirm that the runtime records host-visible events, fast dispatch is enabled and the graph uses only the declared queue. Polling a single event does not replace error handling or draining all queues in a general-purpose service. This opt-in benchmark helper does not change production runtime settings.

### Crossover

Six processes each ran four blocks of 401 timed calls per graph. Half used finish, event, event, finish and the others used the opposite order. Reader and helper placement remained fixed. The [block summaries](results/event_crossover.csv) contain 9,624 calls per wait method.

| Method | Median wait (µs) | P99 wait (µs) | Waits ≥900 µs | Submitter CPU time / elapsed time |
|---|---:|---:|---:|---:|
| CQ0 finish | 13.957 | 31.210 | 5 | 82.4% |
| CQ0 event | 12.644 | 18.365 | 0 | 94.2% |

CPU fractions use summed thread CPU time over summed dispatch-through-completion wall time. These short blocks did not reproduce the previous sustained episode with either method. To detect sustained waits, compute the median synchronization time in every consecutive window of 32 calls within each graph and process. A median of at least 900 µs fails the check. Keep isolated outliers in the reported counts.

### Event polling with the usual worker pools

The [first event trial](results/accelerator_event.csv) used 140 new processes and 84,280 calls. The 12.815–14.317 µs forecast interval covered all six positive holdouts. Median synchronization was 12.784 µs. The [rolling wait check](results/sync_event.csv) still failed. Pair 52's candidate worker had a sequence of roughly 19 slow calls per graph. The worst 32-call median reached 966.3385 µs. Polling by itself did not prevent sustained waits. Run `python3 benchmarks/tenstorrent/accelerator.py --event` to reproduce this failure.

### Direct dispatch with host-visible events

Polling still leaves a handoff when Metal submits an event to its dispatch workers and waits for them to finish issuing commands. In the slow sequence of the previous trial, the submitting thread consumed about 60 µs of CPU time during calls lasting about 1 ms. That pattern is inconsistent with spending the full delay actively polling. To remove this handoff, the dedicated benchmark process selects Metal's pass-through thread pool before creating the mesh. In the tested build this executes each enqueued host task on the caller and also bypasses the separate copy pool.

Run the same event benchmark worker with this environment setting scoped to one process, substituting your own worker script.

```sh
TT_MESH_PASS_THROUGH_THREAD_POOL=1 python3 my_worker.py
```

This trades parallel host submission for predictable execution on a pinned core. It may reduce throughput for large graphs or concurrent copies. Check for support in the runtime source before use. Keep it out of the service environment. No server configuration or shared Metal binaries were changed in this study.

The [marker comparison](results/markers.csv) alternated groups of four processes in pooled, direct, direct, pooled order twice. Each ran two blocks of 401 calls per graph. The eight pinned pool workers observed under standard dispatch were absent in the direct processes. All configurations still had the CQ0 reader. Diagnostic timings include an extra clock read between marker submission and the poll. The independent release trial omits this clock read.

| Method | Calls | Median synchronization (µs) | P99 (µs) | Maximum (µs) |
|---|---:|---:|---:|---:|
| Event with worker pools | 6,416 | 12.745 | 19.357 | 649.663 |
| Event with direct dispatch | 6,416 | 12.134 | 14.288 | 229.969 |

Direct dispatch kept the submitting thread busy for roughly the full measured interval. The diagnostic runs did not reproduce a sustained stall, so they cannot establish its precise source.

### Independent direct-dispatch trial

All 140 fresh processes used the pass-through setting and event polling. Each process had its own PID and ran both graphs. The eight pinned dispatch and copy workers were absent in all measured snapshots. The per-graph rolling check passed. Four isolated waits reached 900 µs and one exceeded 1 ms. No calls were excluded.

| Trial | Calls | Median wait (µs) | P99 wait (µs) | Worst 32-call median (µs) | Waits ≥900 µs |
|---|---:|---:|---:|---:|---:|
| Original CQ0 finish | 84,280 | 13.937 | 47.932 | 968.522 | 414 |
| Pooled event | 84,280 | 12.784 | 18.986 | 966.339 | 46 |
| Direct event | 84,280 | 12.214 | 16.431 | 17.168 | 4 |

These are separate runs. The direct trial passed the sustained-delay check under this workload. It does not prove that all stalls have been eliminated. Polling occupied roughly one host CPU while timing. Thread CPU timing brackets the wall timer, so the measured ratio can slightly exceed one.

The [independent medians](results/accelerator_direct.csv) and [synchronization summaries](results/sync_direct.csv) retain the full run. All 2,240 replica comparisons passed. The first 128 records matched the digest saved before holdout collection. All six held-out savings were positive, ranging from 12.985 to 13.396 µs. The forecast was 13.325 µs with simultaneous bounds of −17.395 to 44.045 µs. The interval includes zero, so the estimator abstained.

Pair 17 produced a saving of 44.045 µs. Its baseline process took 84.372 µs on add plus ReLU, including a 67.389 µs median dispatch and a 16.892 µs median synchronization. The same process also slowed on addition alone. This process-wide shift persisted throughout the block. Its cause was not established. The high saving remains in calibration. Run `python3 benchmarks/tenstorrent/accelerator.py --direct` to reproduce the failed release check. The unchanged criteria require both the rolling wait check and a positive interval.

## Sensitivity to transient host load

In the direct trial, the slow baseline worker spent 84.648 µs of median submitter CPU time per call on add plus ReLU. The median wall time was 84.372 µs. Its seven consecutive groups of 43 calls all had medians between 84 and 85 µs. Addition alone took about 60 µs throughout the same worker. Both graphs slowed together, and the extra work appeared mostly in dispatch. This pattern is consistent with a busy sibling hardware thread. The prior trace cannot identify a competing task.

We tested this explanation in [four fresh diagnostic processes](results/burst_control.csv). Each ran both schedules with the same event instrumentation. In the middle two processes, a separate bounded Python loop ran on CPU 15, the SMT sibling of submitter CPU 7, for 90 ms starting just before each timed series. Neither the test nor the calibration changes host scheduling policy. The following values are medians across the two process medians in each condition.

| Sibling load | Schedule | Add + ReLU (µs) | Add (µs) |
|---|---|---:|---:|
| None injected | Continuous | 54.014 | 40.528 |
| None injected | Spaced | 53.919 | 40.377 |
| 90 ms | Continuous | 76.692 | 54.144 |
| 90 ms | Spaced | 53.958 | 40.347 |

Under load, the first spaced bursts still took 77.708 and 77.178 µs for add plus ReLU. The slowdown no longer dominated the process median. The stressed workers ran spaced first and the controls ran continuous first, so order and pressure are confounded across groups. This is a small diagnostic of a specific failure mode.

### Spaced sampling

The [collector](bursts.py) keeps the same 32 initial warmups per graph in the calling harness, then measures seven bursts of 43 calls per graph. Between bursts it waits 100 ms and rewarms with four untimed calls per graph. The alternation continues across boundaries. All 301 timed calls per graph contribute to the process median, including slow bursts. No latency triggers a retry. The pauses add at least 600 ms per process. This estimates warm call latency across time and does not measure continuous throughput. Load sustained over most bursts can still affect the result.

The independent trial uses direct dispatch with the same CPU placement, no injected load, and the same release criteria. Each pair uses distinct processes. The seven bursts within one worker are correlated observations and count as one worker. The rolling synchronization veto still examines every consecutive window of 32 measured calls per graph, including windows that span pauses.

Use `accelerator.measure(..., spaced=True)` inside a dedicated worker after opening the mesh and preparing the graphs. Run `PYTHONPATH=. python3 benchmarks/tenstorrent/accelerator.py --spaced` from the checkout to replay the aggregate release checks without hardware.

### Independent spaced trial

All 140 fresh workers completed the protocol on four Blackhole chips. The [70 independent pairs](results/accelerator_spaced.csv) include five pilot pairs, 59 calibration pairs and six held-out pairs. We saved the joint prediction interval and verified the first 128 workers' digest before the first holdout result. All 2,240 BF16 replica comparisons passed. The four sampled device clocks read 1,350 MHz before and after each series.

Assigned baseline medians ranged from 53.052 to 53.933 µs. Candidate medians ranged from 39.966 to 40.678 µs. The prediction was 13.345 µs saved per call with a joint 90% interval of **12.714 to 13.976 µs**. All six held-out savings fell inside it (13.195, 13.475, 13.176, 12.955, 13.487 and 13.205 µs). This is one successful holdout set. The nominal coverage assumes exchangeable pairs under the same conditions.

The [84,280 measured calls](results/sync_spaced.csv) had a median synchronization wait of 12.464 µs, p99 of 16.411 µs and maximum of 635.495 µs. The worst rolling 32-call median was 14.994 µs. No waits reached 900 µs. The slowest baseline graph burst reached a median of 68.902 µs and remained in the data. This trial passed both checks.
