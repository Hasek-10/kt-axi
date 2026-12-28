# Offline analysis in 1.0.0

Install the wheel or run `python3 -m kt_axi` from the checkout. The examples are synthetic. All analysis commands support global `--json` and `--tokenizer PATH`. No command here starts an accelerator workload.

## Choose a measured decode width

```sh
kt decode efficiency examples/decode.ndjson
kt decode widths examples/decode.ndjson --by workload
kt decode acceptance examples/decode.ndjson --by position
kt decode recommend examples/decode.ndjson --by fixture
```

Supply one JSON object per run per line, with the fields in [the example](examples/decode.ndjson). Use the actual launched width, including the correction row. Width one is greedy with zero speculative groups. Give each run a unique ID and match trials across widths. Use immutable build, hardware, model, config and fixture identities. Include precision, topology and decoding settings in the config identity. Supply output and reference digests from the runner covering tokens, stop state and any required continuation checks. The toolkit compares supplied digests and trusts the upstream oracle.

Count delivered tokens in the timed interval, including greedy tails. Exclude the first token when timing begins after prefill. Supply mean cycle and replay microseconds per group when available. The efficiency report weights these by groups. Prefixes are optional accepted draft counts per group, required for position analysis. Position rates are unconditional fractions of groups reaching each position. Each rejection is counted at its first failed position.

The recommendation maximizes total delivered tokens divided by total elapsed time across matched samples. Exact ties favor smaller widths. This descriptive ranking does not establish significance or predict new prompts. Wasted rows count unused draft slots. Break-even acceptance holds elapsed time and all other emissions fixed and solves for the accepted drafts needed to match greedy. Values above one are unattainable under that assumption.

For archived G/2/3/4 summaries pass multiple files and `--resident-archive --build ID --model ID --hardware ID --config ID --verified`. Each file maps fixture names to modes with ctx, n, visible, us, groups, emitted, cycle_us and resident replay fields. The adapter uses the filename stem as trial and strips trailing digits for the workload. Only attest verification after checking external parity reports. Aggregate counts cannot recover per-position prefixes.

## Examine the critical path

```sh
kt optimize opportunities examples/trace.ndjson
kt optimize bottlenecks examples/trace.ndjson --by layer
kt optimize simulate examples/trace.ndjson --stage recurrence --faster 20
kt optimize imbalance examples/trace.ndjson --by core
kt optimize correlate examples/trace.ndjson --annotations examples/operations.ndjson
kt optimize roofline examples/trace.ndjson --annotations examples/operations.ndjson --tflops 20 --dram-gbs 200 --link-gbs 32
kt trace timeline examples/trace.ndjson --format perfetto -o demo-trace.json
```

See [trace format and clock rules](TRACE.md). Opportunities and bottlenecks rank the effect of removing one stage or layer at a time. Simulation cuts the specified duration by the requested percent. Replay preserves dependencies, lane order, residual waits and measured gaps. In the example a 20% cut in recurrence saves 2 of 13 microseconds. Concurrent lane times overlap. Independent savings cannot be added. Throughput covers traced windows only and requires committed counts throughout. Compare predicted gains with clock bounds. Unaligned host-bracket groups are excluded from replay and imbalance. Missing bounds mean uncertainty is unknown. Raw Blackhole exports remain separate per chip.

Chip or core lag measures last marked completion relative to the earliest peer within a group. Synchronization waits include marked collective waits and waits with completion dependencies. Different instrumentation coverage can produce apparent imbalance.

Repeat `--annotations PATH` to join producer exports by exact fixture, group and span id. Use the same selection as the trace. Each annotation supplies new fields on an existing span. Duplicate fields and unknown keys fail. Labels may also be embedded directly. The path groups runtime, Forge operation, TT-NN operation, Metal kernel and collective labels and counts untagged spans. Independent benchmark suites lack shared IDs and cannot establish these links.

Supply FLOPs, DRAM bytes and link bytes per measured span, using explicit zero for unused resources. Give sustainable rates for that same scope in decimal TFLOP/s and GB/s. The largest of the three time floors determines the modeled limiter under perfect overlap. Below-floor measurements flag inconsistent assumptions. Spans without counters are skipped. Headroom is an ideal bound.

## Record and compare experiments

```sh
head -1 examples/decode.ndjson > greedy.json
tail -1 examples/decode.ndjson > three.json
kt history record greedy.json
kt history record three.json
kt history compare greedy three --allow width
kt history search writing
kt history rejected --kernel gdn
kt history similar --build demo
kt history best --metric committed_tok_s
```

Use global `--home DIR` to isolate a ledger. Records persist in experiments.jsonl under a file lock. Repeated IDs and repeated trials of the same fingerprint fail. Set reason to retain rejected measurements. A mismatched output is rejected automatically. Best returns one fastest verified observation per comparable fixture, context, reference and token count. Similar filters by exact build, optionally kernel. HEAD resolves in the current Git checkout. Changing build, config, kernel or width in a comparison requires an explicit --allow for each. Hardware, model, workload, fixture and output constraints always hold.

Attach a run object as experiment on each trace group to enforce matched fingerprints and output parity in trace compare. Legacy untagged pairs show unverified parity. Keep secrets and raw prompts outside manifests.

## Cache archived profiles

Use `kt tt-zones profile_log_device.csv --cache` then `kt tt-hotspots profile_log_device.csv --cache`. Compare and regress accept the same flag. The opt-in cache shares per-core aggregates across limits, metrics and compatible filters. Cache keys include device, inode, size, nanosecond modification and change times, parser schema and filters. Use trusted immutable local files. The cache relies on filesystem metadata and has no automatic eviction. Delete the profiles directory under the ledger home to reclaim space.

## Python interface

Import public functions from kt_axi.api. The decode function accepts an iterable of run dictionaries. The optimize function accepts a trace path. Both take the operation as their second argument and return the CLI JSON structure. Use record and history with a Ledger instance. The fingerprint function hashes experiment identity with SHA-256. CachedProfile wraps an open text stream and a cache directory for zones and hotspots.

```python
import json
from kt_axi.api import decode, optimize

with open("examples/decode.ndjson") as stream:
    print(decode(map(json.loads, stream), "recommend"))
print(optimize("examples/trace.ndjson", "simulate", stage="recurrence", faster=20))
```

## Archive validation on December 27, 2026

The CPU-only QuietBox replay used 56 Blackhole files and 19,898,033 paired zone events. Every cached zone report equaled its fresh scan. Fresh zones took 51.344 s, populating the cache via hotspots took 52.064 s and repeated zones took 0.269 s. These are sequential wall times from one run with warm filesystem effects. The timings exclude tokenization.

Across the 112 top-eight zone and hotspot responses the Qwen3.8-Flash-Next tokenizer counted 63,199 compact JSON tokens, 50,045 default tokens and 42,391 selected tokens including newlines. Selection saved 32.9% against JSON. Reproduce with the optional tokenizer dependency and `python benchmarks/replay_cache.py ARCHIVE_ROOT TOKENIZER_JSON`.

Two reversed-order resident passes across eight fixtures gave the following pooled after-first decode rates. Each cell covers eight measurements. External parity checks were supplied by the experiment runner.

| Workload | Greedy | Width 2 | Width 3 | Width 4 |
| --- | ---: | ---: | ---: | ---: |
| Hermes | 169.59 | 152.64 | 161.12 | 157.48 |
| Writing | 171.33 | 145.33 | 150.31 | 147.30 |

Greedy won both workload pools. Two Hermes fixtures favored a wider kernel. The private captures and model files remain outside this repository.

## Multi-stage replay and compiler dispatch records

```sh
kt optimize scenario examples/trace.ndjson --changes examples/changes.json --paired-savings-us 1.1 0.9 -0.1
```

Each change selects a stage, optionally restricted to a chip, core or layer. A positive cut_pct shortens service time and a negative one lengthens it. Alternatively set duration_us per matching span. For waits this affects only the service after required producers finish. Set gap_us to replace the delay after lane and explicit dependencies. Completion dependencies still constrain the start of residual service. Changes apply together so another lane can become critical. Overlapping rules and selectors matching no span fail. The example reduces 13 µs to 10.9 µs. Its observed calibration samples disagree on direction.

Python accepts the same list through `optimize(path, "scenario", changes=rules)`. The optional paired_savings_us sequence uses measured baseline minus candidate time in microseconds for the same scope as the total modeled window. Use separate calibration observations. The direction check flags mixed signs, zero or contradictions. It makes no statistical claim. An uncalibrated result or one with conflicting directions needs further measurement.

### Collecting a linked execution

```sh
kt trace capture profile_log_device.csv --input blackhole --run-id run42 --zone-prefix my_kernel --rows 1 --fixture prompt1 -o device.ndjson
kt optimize correlate device.ndjson --compiler compiler.ndjson --dispatch dispatch.ndjson
```

Capture the runtime's actual invocation ID as run-id and keep the exact matching scope across all inputs. The optional zone prefix restricts the import to instrumented events. The raw importer retains each chip, host run ID, trace ID, trace counter and source basename. A missing trace ID or counter becomes the string "-". A source filename is a label and may be shared by multiple kernels.

Each compiler record identifies a lowered operation in one artifact. Export compiler locations before and after lowering with `kt_axi.api.lowering(source, lowered, artifact)`. Source dictionaries contain location and forge_op. Lowered dictionaries contain op_id, ttnn_op and a locations list that allows multiple source operations per fused operation. Multiple lowered operations may use the same source location. Keep the artifact digest and operation IDs with the executable. Example record shapes follow.

```json
{"artifact":"build-digest","op_id":"17","forge_op":"ttir.transpose","ttnn_op":"ttnn.permute","locations":["model:7:2"]}
```

For each device dispatch, the runtime must supply the actual artifact and operation ID plus the device profiler identifiers from that execution. Record one line per dispatch and chip. IDs are strings. Never manufacture this file by aligning timestamps or sorting unrelated captures.

```json
{"artifact":"build-digest","op_id":"17","ttnn_op":"ttnn.permute","runtime":"decoder","run":"run42","chip":"0","host_id":"1024","trace_id":"-","replay_id":"-"}
```

All compiler operations in the selected map must be dispatched, and every dispatch must match a device span. Duplicate dispatch keys, conflicting names and unmatched device spans fail. The caller must preserve real identifiers. This check cannot authenticate a producer's statements. Strict correlation excludes manual sidecar annotations.

### Reproduction and limits

Run `python benchmarks/tenstorrent/lineage.py` with kt-axi and TT-MLIR installed to exercise the location exporter on the compiler suite. Its operation IDs are traversal indices for those specific modules. Targets use mock system descriptions. A production runtime needs its own instrumented export.

The private archive harness `python benchmarks/tenstorrent/replay_scenarios.py DIRECTORY` reads verify272a/b and verify273a/c text logs. It checks parity and proposal hashes. For each fixture, calibration excludes that fixture. The host component subtracts nested replay from the wall interval. Replay uses a median paired delta and the remaining modeled stages use candidate medians. These are disjoint accounting intervals reconstructed from means. They do not resolve per-group overlap. Reported errors are group-weighted means of absolute differences between fixture means. The single-stage control uses commit on 272 and host on 273. The separate-process trials remain essential for detecting changes in host scheduling.

## Policy and request analysis

The following examples use small synthetic fixtures.

```sh
kt decode policies examples/policy.metrics --by workload
kt decode history-depth examples/policy.metrics --width 3
kt decode acceptance examples/policy.metrics --conditional
kt decode recommend examples/policy.metrics --objective request-latency
kt decode acceptance examples/decode.ndjson --conditional
kt optimize memory examples/memory.ndjson
kt history index
```

Use the original VERIFY275H, 276B/C, 277C/D/E or 278A/B/C runner .txt logs or filtered .metrics files. Keep original filenames so host, serial, batched and mixer variants can be labeled correctly. Unknown filenames with the same paired arms use neutral control and variant names. Trials are scored separately. Arm codes are scoped to a suite. In VERIFY277D, arm 4 seeds four history rows on the three-row verifier. Raw logs require matching PARITY signatures, SELECT widths and counts, successful adaptive measurements, draft proof hashes and DEPTH counts. Different policies can legitimately have different draft hashes. ALIGN is associated with the next PARITY in a serial log. Do not interleave workers. The checks cannot detect an entirely missing fixture without a separate roster.

Use --policy-archive --verified with an externally verified JSON summary. Only use this option if the runner has checked parity independently. Summaries without SELECT use the known suite widths. The older --resident-archive reader is reserved for genuine width sweeps.

First rate divides first hits by groups. Second given first divides second hits by first hits. Missing denominators produce null. For native prefix records --conditional changes the denominator to groups reaching each position. Policy tables always give both first and conditional second rates. The throughput objective pools visible after-first tokens over measured decode time. Request latency minimizes mean TTFT plus decode time. History alignment is inside decode. A null history_ms means no separate timing was reported. Noncycle time is elapsed decode minus group-weighted cycles, which can also include entry, returns and tails. Never add alignment twice. Rankings describe measured arms in that trial.

Memory plans use one NDJSON object per allocation with a half-open lifetime, byte sizes and optional offsets. Capacity is usable space after reservations. Each chip, core and pool is independent. Include offsets for all allocations in a space to detect overlap, high addresses and the smallest observed largest free block. A capacity-only pass cannot establish placement feasibility. Overflow or overlapping addresses cause exit code 1. To constrain recommendations, supply --memory-plans with a JSON object mapping trial stems to arm IDs to allocation arrays. Include every arm. Failed plans are excluded. A capacity-only plan checks byte totals alone.

## Reliability of modeled savings

```sh
kt optimize scenario examples/trace.ndjson --changes examples/changes.json --calibration examples/calibration.ndjson --context toy --scheduler pinned --state warm
```

A separate calibration file contains one held-out prediction and measured saving per independent process pair. Match the window, workload, hardware, build, scheduler placement and intervention. Use context as an immutable identifier for these conditions. Provide an explicit cold boolean or a zero-based request_index within each process. By default only index zero counts as cold. Use an explicit flag when warmup spans multiple requests. Reused process IDs within the selected stratum fail. The tool cannot establish independence from IDs alone.

For a single future pair the split-conformal radius is the ceil((n+1) × coverage) order statistic of absolute prediction errors. The default 90% interval requires at least nine matching pairs. Coverage assumes exchangeable errors. The decision abstains when calibration is missing, underpowered, inconsistent in sign or the interval touches zero. The legacy paired-savings flag supplies a descriptive sign check only. Treat all modeled timings as estimates.

### Simultaneous prediction intervals

Use `--horizon 6 --coverage 0.9` with the scenario calibration options above to cover all six future savings together. The Python equivalent is `forecast(predicted_us, rows, context=..., scheduler=..., cold=False, horizon=6, coverage=0.9)`. Set the horizon and coverage before looking at future outcomes. The default horizon is one. Keep one absolute error per independent process pair, with predictions from a model frozen before calibration.

For n calibration errors and m future errors, the kth smallest calibration error covers all m future errors when their positions in the combined sorted order fall within the first k + m − 1 positions. Under exchangeability the probability is at least

```text
C(k + m − 1, m) / C(n + m, m)
```

Here C counts combinations. Equality holds without ties. Closed intervals include ties. The implementation uses exact integer comparisons to find the smallest eligible k. With k = n, the maximum attainable bound is n / (n + m). At 90% coverage and m = 6, at least 54 calibration pairs are needed. Smaller matching strata produce an abstention without bounds. The nine-pair toy file above illustrates this behavior.

The guarantee is marginal over repeated calibration and future batches under the same conditions. It does not promise coverage conditional on one calibration file, selected recommendations or a changing workload. Separate scheduler placements, warmup states and interventions. A single successful batch cannot validate a population coverage rate.

## Instrumenting a dedicated runner

```python
from kt_axi.api import DispatchRecorder

recorder = DispatchRecorder(run_id, "decode", compiler_records)
with recorder.operation(artifact_digest, op_id, ttnn_name) as dispatch:
    # Register dispatch with the runner's synchronous Metal submission hook.
    # It must report chip, host_id and any trace_id and replay_id per launch.
    run_instrumented_operation(on_submit=dispatch)
recorder.export("dispatch.ndjson")
```

The runner provides the operation, IDs and on_submit integration. The callback accepts keyword arguments. The recorder buffers host start, submission and end timestamps in monotonic nanoseconds. Export after measurement. Device timings come from the matching profiler CSV. Host timestamps measure submission scope and do not imply device completion or a shared clock.

For TT-NN Python operations, use `with recorder.ttnn_hooks(ttnn.decorators, resolve) as dispatch:` around a dedicated synchronous worker. Register dispatch with the same worker's native launch callback. The resolver takes (operation, args, kwargs) and returns the compiler's (artifact, op_id), or None for excluded host operations. The expected operation name must match the runtime name. Supply an explicit compiler/runtime mapping when names differ. Python hook mode requires TTNN_CONFIG_OVERRIDES containing {"enable_fast_runtime_mode":false} before importing TT-NN. Scope this setting to the measurement process. No hooks are installed on import. Missing submits, duplicate IDs, failed operations and incomplete exports fail closed. Native-only runtimes should use the operation context directly.

## History index and validation

The append-only experiments.jsonl remains authoritative. A local experiments.sqlite3 file under --home indexes new records on reads and duplicate checks under the ledger lock. The reader rebuilds after file replacement or truncation. Do not edit existing records in place. To force a rebuild after manual repair, move the SQLite file aside with the ledger idle and run kt history index. Search and best queries limit returned rows. The index contains the same private measurement fields as the ledger.

Run benchmarks/tenstorrent/check_policy.py against the original isolated archive directory for nine suites. Its optional --host-hooks test runs CPU conversions with hidden devices and checks exact tensor equality. See the [four-chip validation](benchmarks/tenstorrent/accelerator.md) for a real TT-MLIR lowering, dedicated TT-NN interpreter and Metal dispatch correlation.
