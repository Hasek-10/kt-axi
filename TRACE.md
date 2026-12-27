# Trace a benchmark

Run the benchmark with timestamps enabled, then capture its output locally.
The CLI never reserves devices or changes a running service. Use a fresh path
for every output. Capture accepts a file or a pipe from a trusted runner.

```sh
kt trace capture samples.jsonl --rows 4 --chips all -o baseline.jsonl
kt trace timeline baseline.jsonl --format perfetto -o trace.json
kt trace critical-path baseline.jsonl
kt trace stalls baseline.jsonl --by layer
kt trace utilization baseline.jsonl --by core
kt trace compare baseline.jsonl candidate.jsonl
```

Use `--fixture` and `--group` for a smaller selection. Use `--chips 0,1,2,3`
to enforce a specific device set. The default `all` accepts the devices provided.
Open the exported JSON in Perfetto. Sampled groups are laid end to end with 100 µs
of synthetic spacing. Use event arguments to identify each group. Real idle time
between groups is unknown. Global `--json` goes before `trace`.

## Instrument a transfer

Collect microsecond timestamps from one clock domain. Buffer events and serialize
after measurement. For example, this synthetic input exercises the complete CLI.

```python
import json
from kt_axi.handoff import handoff
record = handoff(fixture="example", group=0, rows=4, layer=12, generation=3,
                 source=(0,"reader"), destination=(1,"unpack"),
                 ticks=[0, 2, 3, 7, 9, 16])
print(json.dumps(record))
```

The six values are observation start, producer ready, transfer issue, remote
visibility, consumer start and consumer completion. Use this helper only when
the source and destination work intervals are known and the delays are waits.
Visibility requires an actual destination marker. An enqueue completion cannot
establish it.

For more complex graphs write one JSON object per line. Each has `fixture`
(string), `group` (nonnegative integer), `rows`, optionally `generation` and
`committed`, plus a nonempty `spans` list in topological order. Each span has a
unique string `id`, string `chip` and `core`, integer `layer`, `stage` name,
`start` and `end` in microseconds relative to group start and a `kind` of
`work`, `wait` or `boundary` (mixed or unknown). Use separate cores for concurrent
resources. `after` lists IDs required before start. A wait can also specify
`until` IDs that must finish before it ends. A lane implicitly depends on its
previous span. Report optional per-chip `clock_error_us` and maximum pairwise
`relative_error_us` when known. Align clocks before submitting generic spans.

## Blackhole clocks

```sh
kt trace capture profile_log_device.csv --input blackhole --fixture warm --rows 4 -o risc.jsonl
```

Each device export becomes its own local group. Use one replay per export.
Nested zones count exclusively toward the innermost zone. RISC labels come from
the CSV. Zone time alone cannot distinguish work from stalls. No inter-device
ordering is inferred from independent reset clocks.

The four-row hub adapter also accepts raw JSONL records with `fixture`, `group`,
`rows`, `committed`, `chips`, ordered per-chip `mhz`, `qsa` layer IDs,
ten `host_ns` boundaries in HOST order and four unsigned 54 × 22 `pages` arrays.
See [the decoder](kt_axi/clock_pages.py) for the specific marker layout.
Use only with the matching all-rank exchange kernel. A synchronized host replay
brackets each chip. Within a group each chip uses a constant offset and measured
rate. All remote producers must enter each exchange before local completion.
Difference constraints bound feasible offsets. Arrows point to the consuming
multicast. The bounds assume the measured rates and protocol are correct.
Inconsistent groups retain local durations and are excluded from critical-path
estimates. Host alignment remains coarser than chip-to-chip alignment.

## Reading results

- Stalls sum observed wait time across lanes, divided by group count. Parallel
  waits can exceed wall time. Utilization classifies the observed lane windows.
  A zero marked-work percentage can mean missing work markers.
- Critical-path analysis removes one named stage across every lane per group,
  preserving fixed order, gaps and required producers. It recomputes the latest
  completion and averages savings over modeled groups. These optimistic,
  nonadditive estimates ignore changing resource contention and unseen edges.
- Compare checks group keys, row count, lanes, source, generation and committed
  count. Positive values favor the candidate. Per-stage differences are lane
  time. Match workload inputs and verify output parity separately.
