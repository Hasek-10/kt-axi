# Offline analysis in 1.0.0rc1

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
