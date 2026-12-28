# kt-axi

A small Python toolkit for kernel benchmarks. Summarize noisy logs, serialize trusted runners, and check whether a speedup survives paired measurements. Commands print [TOON](https://toonformat.dev/reference/spec) for short results and shared-column output for large tables. Put `--json` before the command for structured JSON. Errors use stdout.

[Token benchmark](benchmarks/README.md) · Five accelerator logs, three queries each. With the same four selected fields, the TOON responses used 41.2% fewer tokens in total than compact JSON. A hand-written awk projection was smaller still.

Python 3.10 or newer on Linux. The default installation has no runtime dependencies. No accelerator required to analyze existing logs.

[Offline analysis in 1.0.0](ANALYSIS.md) covers policy comparisons, request costs, memory pressure, calibrated simulation intervals, runtime instrumentation, measured decode widths, experiment history, trace replay, roofline estimates, cross-library joins and cached profiler queries.

[Four-chip Blackhole validation](benchmarks/tenstorrent/accelerator.md) covers Forge-to-Metal correlation, host contention and independent calibration with six held-out pairs.

## Large tables in v0.7

Starting at **16 displayed rows**, the CLI and Python `compact(result)` print columns that stay constant once on an `all rows:` line. Changing fields keep their original order in a space-separated table. Strings containing spaces are quoted. If all columns are constant, one column remains to preserve the row count. If none are constant the table still uses spaces. Counts, cursor metadata and limits are preserved.

The cutoff uses the visible page length, so the default eight-row results page still uses TOON. Use `kt --format toon results --limit 100` to keep the old CLI format. Python callers wanting the previous byte heuristic can pass `compact(result, "auto")`. Explicit shared, space, TSV, TOON, auto, tokenizer and JSON modes keep their existing behavior. Prefer `--json` for machine parsing.

[Tenstorrent operation benchmarks](benchmarks/tenstorrent/README.md) cover TT-Metalium device traces, TT-NN host operations and TT-Forge compiler lowering. The 680-row measurement that motivated this change used 11,406 Qwen tokens with both shared output and measured layout selection. Median rendering took 1.89 ms and 43.32 ms respectively on that workload.

## Try it

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
python examples/demo.py
```

The demo creates ten synthetic logs in a temporary directory and reports a paired comparison. The installed commands `kt` and `kt-axi` are equivalent. Use the virtual environment to avoid shadowing other tools named `kt`.

## Capture a measurement

```sh
echo 'KT part=replay rows=4 us=125.4 eq=yes fixture=demo output=abc' > sample.out
kt log sample.out
kt ingest baseline sample.out
kt results --run baseline
kt results --part replay --fields part,rows,us,eq
kt --json results --run baseline
kt log sample.out --grep 'part=replay' --limit 3
```

A runner writes one line per measured stage. Start the line with `KT `, then space-separated key=value fields. Quote values containing spaces. Use `us` for microseconds or `cycles` for cycles per token. Optional `rows`, `ctx` and `samples` are integers. A runner must check correctness itself before writing `eq=yes`. Give `fixture` a stable identity covering the input, model and settings held fixed. Set `output` to a digest of the verified output sequence. The example uses placeholders.

```sh
kt run --timeout 300 trial-1 -- ./my-runner --rows 4
kt results --failed
kt log .kt-axi/trial-1.out
```

Run only trusted, foreground commands. The process runs locally with your permissions, without a shell wrapper. Its combined output stays in the ledger directory. Timeout kills the process group. A nonzero exit, a failure marker, a failed equality check or no KT rows marks the run failed. Exit codes are 0 for success, 1 for a recorded failure and 2 for usage or input errors.

The default directory is `.kt-axi`. Set `KT_AXI_HOME` or pass `kt --home DIR` for a shared local directory. A blocking advisory lock serializes cooperating invocations in that directory. It does not reserve hardware, inspect unrelated processes, reset chips or stop services. For remote use, install on the compute host and run through SSH. Keep raw logs private as they may contain sensitive data.

The results command returns the latest eight matching measurements in log order. Use `--part` for prefix matching and `--limit` to change the count. TOON shows one match as a detail view. JSON always returns a count and results array. For Python access, call `kt_axi.api.results(Ledger(".kt-axi"), part="replay")` with Ledger from `kt_axi.ledger`. Acquire `with db.lock():` around direct library operations that share a ledger with writers.

## Automatic calibration and statistical tests in v0.6

Collect at least three independent baseline-only profiles for calibration. Separately collect independent baseline/candidate pairs with the same workload, hardware mapping, profiler settings and warmup policy. Randomize the order within pairs. Plan the sample size, filters and thresholds before looking at outcomes. Use a fresh capture for each role. A copied file is rejected by content digest, but the caller must verify workload identity and independence.

Save a JSON plan with paths relative to the plan file. This short example deliberately demonstrates insufficient evidence.

```json
{
  "controls": ["control1.csv", "control2.csv", "control3.csv"],
  "pairs": [["a1.csv", "b1.csv"], ["a2.csv", "b2.csv"]]
}
```

```sh
kt tt-calibrate plan.json --per-core
kt --json tt-significance plan.json --per-core --alpha 0.05
kt --format shared tt-significance plan.json --zone BRISC-KERNEL --min-calls 10
```

Both commands read raw Blackhole device exports. Calibration uses mean time per call for each device, RISC and zone, optionally split by core. The threshold is the largest of the observed control range, 0.1 microseconds and 0.5% of the control median. Override the last two floors with --min-us and --min-percent. A range is a practical noise estimate sensitive to outliers. It is not a confidence interval. Use identical filters and settings for both commands. The test recalculates thresholds directly from the plan. More controls can reveal wider variation.

Each pair contributes one candidate-minus-baseline difference per group. The one-sided [sign test](https://www.itl.nist.gov/div898/software/dataplot/refman1/auxillar/signtest.htm) uses the exact upper binomial tail at probability 0.5 for the number strictly exceeding the threshold. Ties count as non-exceedances, a conservative choice. The null is that each independent pair has at most a 50% chance to exceed the calibrated threshold. The [Holm adjustment](https://stat.ethz.ch/R-manual/R-devel/library/stats/html/p.adjust.html) controls family-wise error across the full calibrated family, including incomplete groups as non-rejections. The CLI sorts by raw p then descending median delta. --limit affects display only. Values are calculated before rounding. Calls, cores and zones within one capture never count as independent runs.

Only groups present with sufficient calls in every control and positive control median are calibrated. Check excluded and incomplete counts. Candidate-only groups are outside the calibrated family. Use tt-compare to inspect group changes. The test requires a complete set of pairs for each tested group. At alpha 0.05, one group needs at least 5 pairs and 100 groups need at least 11 for any rejection to be possible. The min_pairs value is a mathematical lower bound, not a power guarantee. Repeatedly testing while collecting pairs or choosing filters after seeing results invalidates the stated error guarantee.

| Exit | Meaning for tt-significance |
|---|---|
| 0 | No significant regression detected among tested groups. This does not establish equivalence. |
| 1 | At least one group passed the adjusted significance test for a slowdown. |
| 2 | Invalid data, reused profiles or no testable groups. |
| 3 | Too few independent pairs for a rejection to be possible. |

Python callers can use `kt_axi.api.profile_sample(stream, per_core=True)` once per file, then `calibrate(controls)` and `significance(controls, pairs)` on the returned samples. Keep the same selection for all inputs. Memory scales with retained summary groups across profiles. The existing tt-regress command remains a single-pair screening tool.

## Regression checks and tokenizer-aware tables in v0.5

```sh
kt tt-regress baseline.csv candidate.csv --min-percent 5 --min-us 0.1
kt --json tt-regress baseline.csv candidate.csv --per-core --min-calls 10
python -m pip install '.[tokenizer]'
kt --tokenizer /path/to/tokenizer.json tt-hotspots profile_log_device.csv
```

Use two comparable Blackhole device exports with the baseline first. The default check flags positive increases in mean microseconds per call meeting both 5% and 0.1 microseconds, with at least one call in each run. These are screening defaults. Choose thresholds for your workload. The detector checks all matched groups before returning the largest eight slowdowns by absolute time. Use --limit to see more. Device, RISC, zone, metric, per-core and coordinate options work as in tt-compare. Total time requires equal call counts. Zero baselines and groups below --min-calls count as skipped. Added and removed groups appear in the counts only. Thresholds use unrounded timings. A flagged group warrants investigation. Use paired experiments to test significance.

Exit codes for tt-regress are 0 for no flags among eligible groups, 1 for any flags, and 2 for invalid or incomplete data, including no eligible groups. Check skipped and coverage counts even on success.

For any table command, --tokenizer loads a local Hugging Face tokenizer.json with the optional tokenizers package. It measures TOON, TSV, space-separated, shared-column and compact JSON responses including the final newline, without padding, truncation or special tokens. Ties favor the first format in that order. Space-separated tables quote strings with spaces. The shared layout uses an all rows line for constant fields. Use --format shared to request it directly. Without a tokenizer, --format auto retains the v0.4 byte heuristic. Use --json alone when a fixed schema is required.

```python
from kt_axi.api import regressions
from kt_axi.output import load_counter, select_output

with open("baseline.csv", newline="") as a, open("candidate.csv", newline="") as b:
    report = regressions(a, b, min_percent=5, min_us=0.1, per_core=True)
count = load_counter("tokenizer.json")  # reuse across reports
layout, text, tokens = select_output(report, count)
print(text)
```

## Per-core hotspots and run comparisons in v0.4

```sh
kt --format auto tt-hotspots profile_log_device.csv --device 0 --risc BRISC --zone BRISC-KERNEL
kt tt-compare baseline.csv candidate.csv --metric mean
kt --json tt-compare baseline.csv candidate.csv --per-core --limit 20
kt tt-compare baseline.csv candidate.csv --device 0 --core 2,3 --metric max
```

Both commands read raw Blackhole device CSVs. Choose mean time per call (default), max for the longest call, or total for accumulated inclusive work. Check call counts and compare the same workload. Device slots and core coordinates must refer to equivalent hardware across runs.

Hotspots rank by descending time in microseconds for each device, processor, zone and X,Y coordinate. The ratio divides that time by the median across all observed cores in the same device, processor and zone, including the selected core. A ratio of 2 means twice the median. A zero median gives null. A group with one core has no independent peers. Inspect unmatched event counts before interpreting timings.

Comparisons match by device, processor and zone. Add --per-core for coordinate matching or --core X,Y for one coordinate. Each file uses its own clock. Positive deltas mean the candidate took longer. Percentages use the baseline as denominator and are null for a zero baseline. Matched rows appear first by absolute time change, then added and removed rows with missing times and deltas set to null. The summary counts all groups before --limit. Empty selections, unmatched zone boundaries and disjoint selections raise errors. These descriptive comparisons do not test statistical significance. Use kt ab for paired experiments.

```python
from kt_axi.api import hotspots, compare_profiles

with open("baseline.csv", newline="") as a:
    print(hotspots(a, device=0, metric="mean", limit=8))
with open("baseline.csv", newline="") as a, open("candidate.csv", newline="") as b:
    print(compare_profiles(a, b, per_core=True, metric="total"))
```

## Raw Blackhole profiles and incremental reads in v0.3

```sh
kt tt-zones profile_log_device.csv --limit 12
kt --format auto tt-zones profile_log_device.csv --device 0 --risc BRISC --zone BRISC-KERNEL
kt --json results --cursor start --limit 32 --fields run,part,us
kt --json results --cursor tail
```

Use `kt_axi.api.zones(stream, device=None, risc=None, zone=None, limit=8)` with a UTF-8 CSV opened with newline="". The reader streams the Blackhole device export, pairs ZONE_START and ZONE_END in file order by slot, core, processor, timer, host run, trace, replay counter and zone name, and uses a stack for nesting. It ranks device/processor/zone groups by summed inclusive cycles and converts mean and maximum to microseconds using the capture frequency. Concurrent cores and nested zones overlap. These totals measure accumulated work, not elapsed inference time. Calls count individual paired events. The report counts ignored event types and unmatched starts and ends separately after filters. Check those counts before trusting incomplete captures. Reversed durations and malformed records fail. Memory scales with open zones and distinct groups.

For forward pagination use `results(db, cursor="start", limit=32)` or the CLI above. To watch future appends only, initialize with `tail`. Save each response's cursor after processing it successfully and pass it back as `--cursor VALUE`, including after an empty poll. Keep run, part and failed filters fixed. Each page reports its own count and whether more matches are already available. Keep polling while more is true. Pages can end inside a run. The cursor seeks directly to the last ledger line and checks its fingerprint and filters. Use it only with the same append-only ledger. Restart from start if the ledger is rewritten. Empty ledgers return start. Requested fields absent on a page are null so sparse data stays readable. Cursor mode excludes --after, --count and --group-by. Without a cursor the existing newest-results behavior is unchanged.

## Smaller queries in v0.2

```sh
kt results --failed --count
kt results --after baseline --group-by part --limit 5
kt --format auto results --fields part,rows,us,eq --limit 100
kt --format tsv results --part replay
```

`--after` takes an existing run ID and excludes that run and everything before it in append order. An unknown ID is an error. Filters apply after the cursor. Counts cover every matching measurement before limiting, including one placeholder per empty run unless a stage filter excludes it. Group by part, run, eq or failed for the most frequent groups. A failed run can contribute multiple measurements. Check the count before advancing a cursor past a limited result. Python callers can pass `after`, `count_only` or `group_by` to `kt_axi.api.results`.

For results, tt-ops, tt-zones, tt-hotspots, tt-compare and tt-stages, `--format auto` picks the shorter UTF-8 representation of TOON and tabular text. Byte length approximates token cost. The `tsv` mode keeps scalar metadata and table labels on separate lines, then emits a tab-separated header and rows with the same scalar escaping as TOON. Strings with tabs or newlines use JSON escapes. Use `--json` for a stable machine interface. Other commands retain TOON by default.

## Inspect Tenstorrent profiles offline

```sh
kt tt-ops ops_perf_results.csv --limit 10
kt --format auto tt-ops ops_perf_results.csv --device 0 --op Matmul --metric trisc0
kt --json tt-stages checked-profile.out
```

`tt-ops` reads a [TT-Metal Tracy operations report](https://github.com/tenstorrent/tt-metal/blob/main/tools/tracy/process_ops_logs.py). It ranks operation/device pairs by summed duration and reports calls, mean and peak in microseconds. Concurrent devices and overlapping operations make these sums unsuitable for measuring wall time. Use a case-sensitive operation prefix and an exact device ID. Each row needs OP CODE, DEVICE ID and the selected duration column in nanoseconds. Run `kt tt-ops --help` for kernel, firmware, host, individual processor and Quasar metrics. Choose a column present in your export. Filtered rows with missing names, IDs or timings count as skipped. Malformed durations and missing columns raise errors.

`tt-stages` lists cycles per token for every parsed stage of a single checked tt-lab log. Both inspectors leave the ledger unchanged and require no device access. Only use checked measurements for paired experiments.

```python
from kt_axi.api import ops, stages

with open("ops_perf_results.csv", encoding="utf-8-sig", newline="") as stream:
    print(ops(stream, device=0, metric="kernel", limit=5))
with open("checked-profile.out") as stream:
    print(stages(stream))
```

## Run a paired experiment

```sh
kt experiment trial --part replay --min-percent 0.5 --pairs 5 \
  --a '["./baseline","--rows","4"]' --b '["./candidate","--rows","4"]'
```

Only pass trusted command arrays. This writes the plan and argument hashes before execution, holds the ledger lock, runs two warmups, then alternates AB and BA. Each command must produce a checked measurement with fixture and output identities. Use a new experiment name for each attempt. Successful measurements exclude warmups. Default timeout is 600 seconds per invocation.

## Compare two versions

Fix the threshold, workload and number of run pairs before testing. Warm up A and B once each and exclude both warmups. Alternate AB and BA in execution order. List the baseline first within each pair in the plan, regardless of execution order.

```json
{
  "part": "replay",
  "metric": "us",
  "min_percent": 0.5,
  "pairs": [["a1","b1"], ["a2","b2"], ["a3","b3"], ["a4","b4"], ["a5","b5"]]
}
```

Save as `plan.json`, collect the named runs, then execute `kt ab plan.json`. The CLI requires at least five disjoint pairs and a single checked measurement for the chosen part in each run. Fixture, output and shape fields must agree. It rejects a second analysis of the same pairs and metric under a different threshold. The runner is responsible for enforcing the declared workload and collection order.

The method follows [Tenstorrent tt-lab](https://github.com/tenstorrent/tt-lab/blob/main/docs/tools.md). Bootstrap 10,000 means of paired relative cost changes, using seed zero. Negative changes are faster. The entire 95% percentile interval must clear the chosen threshold for a directional verdict. An interval entirely within the tolerance gives “no difference”. Other results are inconclusive. Run pairs are the sampling unit. Tokens inside one run are correlated.

Inspect `runs.jsonl` for measurements and SHA-256 log hashes and `comparisons.jsonl` for costs, inputs and verdicts. Archive your source revisions, build flags and binaries separately. A log hash alone cannot identify a build.

## Import tt-lab

Capture both stdout and stderr from one successful tt-lab run built with profiling enabled and executed with `--check --profile`. Ingest it with the exit status already checked by the caller.

```sh
kt tt-lab a1 a1.out --fixture fixed-input-v1 --stage total
```

This importer requires a checked logits result, next-token IDs and a unique positive stage timing. It hashes the token IDs and records cycles per token. Use `metric` of `cycles` and the same stage name in the comparison plan. This project is independent of Tenstorrent.

## Development

```sh
python3 -m unittest discover -s tests -v
python3 -m kt_axi --help
```

This portable edition handles logs, local execution and comparisons. Private service management, model-specific runners and machine configuration stay outside the package.

### Dependency traces

Use [trace capture and analysis](TRACE.md) to inspect per-group transfers, waits,
resource coverage and modeled critical-path savings. The CLI reads local benchmark
output and exports Perfetto JSON without requiring hardware access.
