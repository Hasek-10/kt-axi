# Benchmarks

[Tenstorrent operation suite](tenstorrent/README.md) · TT-Metalium, TT-NN, TT-Forge and kt-axi timings with reproducible scripts and CSV data.

## Token benchmark

We measured what an agent reads back from a kernel measurement query. Each task asks for stage, row count, microseconds and correctness flag in log order. A missing value stays missing. Five separate four-row accelerator runs each contributed 68 KT measurements. Each response was checked against the source projection. All 15 queries matched for each interface.

## Mean response tokens

| Task | Rows | SSH grep | SSH awk | Full JSON API | Selected JSON API | Earlier kt | kt-axi TOON |
|---|---:|---:|---:|---:|---:|---:|---:|
| Replay timing | 1 | 26 | 11 | 50 | 30 | 42 | 23 |
| Verification stages | 51 | 1,071.2 | 486 | 1,837.2 | 1,017 | 863.6 | 603 |
| All stages | 68 | 1,717.2 | 624 | 2,790.2 | 1,326 | 1,106.8 | 769 |
| Sum for one of each | 120 | 2,814.4 | 1,121 | 4,677.4 | 2,373 | 2,012.4 | 1,395 |

Across the three tasks, kt-axi reduced response tokens by **50.4% versus grep**, **41.2% versus field-selected JSON** and **70.2% versus full JSON**. The earlier internal tool included a run identifier on every row. Removing that repetition and changing the single-result format contributed to the 30.7% reduction versus that tool. The single-row TOON table originally took 31 tokens. A detail view took 23.

kt-axi used 24.4% more tokens than a custom awk projection. It emits headerless CSV with empty cells. It wins on response size when the caller knows the schema. The TOON response includes names and explicit nulls. The large queries overlap and dominate the totals. Use the first line for workloads dominated by single-stage lookups.

## Standard formatted JSON baseline

The [TOON benchmark](https://toonformat.dev/guide/benchmarks) uses o200k_base and two-space indentation for its primary JSON comparison. With the same field selection, the three formatted JSON responses took 52, 1,774 and 2,326 tokens. The combined **4,152 → 1,395 tokens** is a **66.4% reduction**. This comparison includes the CLI's single-result detail view and the JSON envelope. It measures the complete responses, including presentation choices. The corresponding synthetic JSON totals are 51, 1,801 and 2,396.

## Method and scope

The [AXI guidelines](https://axi.md/) recommend compact output, small default schemas and field selection. The [published GitHub study](https://github.com/kunchenguid/axi/blob/main/bench-github/published-results/STUDY.md) repeats each task five times with an agent and a judge. Our kernel adaptation uses deterministic field checks and five logs. It measures response tokens only. It is an independent benchmark with no official AXI score.

* Count each stdout response separately with tiktoken 0.12.0, o200k_base, including its final newline. Exclude commands, tool envelopes, SSH setup, ingestion, prompts, cached context, reasoning, retries and answers. These counts cannot predict total agent billing or latency.
* SSH ran grep on the requested KT prefix and awk on the same source files. We also ran the existing remote kt results command with a run filter and sufficient limit. The local harness replayed the KT lines and matched remote grep and awk counts. The earlier tool and private logs are excluded from the distribution.
* JSON is the local Python results API serialized by `kt --json` with compact separators. The selected API and TOON use `--fields part,rows,us,eq` and the same limit. No live HTTP or model API was called. SSH itself does not set the token cost.
* The fixtures share a schema and differ in values. The five repetitions measure those fixtures only. No confidence claim about unrelated workloads is implied.

## Reproduce

Install from the project root in a virtual environment.

```sh
python -m pip install . tiktoken==0.12.0
python benchmarks/tokens.py
python benchmarks/tokens.py run1.out run2.out run3.out run4.out run5.out
```

The first call uses five generated fixtures. The second uses your own successful logs. Use lines beginning with `KT part=`, simple stage identifiers, numeric rows and microseconds, and yes/no equality flags. Each log should contain one verify_replay row and at most 10,000 rows. The independent awk reader here handles this specific benchmark schema. It is unsuitable for general quoted KT fields.

| Synthetic task | grep | awk | Full JSON | Selected JSON | TOON |
|---|---:|---:|---:|---:|---:|
| Replay | 26 | 12 | 52 | 29 | 22 |
| Verification | 1,326 | 612 | 2,202 | 1,029 | 630 |
| All | 1,768 | 816 | 2,933 | 1,369 | 834 |

## Adaptive tables in v0.2

Running the harness without arguments generates five synthetic logs. Using o200k_base, the single, verification and full queries averaged 22, 576 and 763 tokens with auto versus 22, 630 and 834 with default TOON. The sum fell from 1,486 to 1,361 (8.4%). The harness checks the selected values against awk. These synthetic measurements are separate from the accelerator logs above. Automatic selection uses byte length and cannot guarantee savings for every tokenizer.

## v0.3.0 on Blackhole with Qwen

The release wheel streamed 56 archived Blackhole profile_log_device.csv files (6,478,472,220 bytes). One file contained only the two header lines and returned no events. The other 55 yielded 39,796,066 events and 19,898,033 pairs, zero unmatched starts or ends and no ignored events. For each file we independently counted starts and ends and compared the sum of end timestamps minus the sum of start timestamps to the total paired cycles. This checks aggregate accounting. Unit tests cover individual pair identities and nesting.

The offline benchmark used the Qwen3.8-Flash-Next checkpoint tokenizer with tokenizers 0.22.2, no added special tokens and a trailing newline. These are response totals. They exclude requests, tool schemas and chat wrappers.

| Workload | Compact JSON | TOON | Auto |
|---|---:|---:|---:|
| Top eight zones per nonempty capture, 55 reports | 29,400 | 24,010 | 23,964 |
| Ten cumulative full ledger reads | 131,581 | 77,445 | 70,880 |
| Ten reads by known run ID | 24,007 | 14,277 | 13,067 |
| Ten cursor reads including continuation metadata | 24,294 | 14,584 | 13,374 |

For each of ten real verification logs, append 68 rows and request run, part, us, cycles, eq and failed. Compare all rows to date with just the newly appended rows. Start the cursor at start, limit it to 68, and reuse each returned cursor. The cursor rows matched the known-run lookup and the suffix of each full response. A second pass with a 31-row limit reconstructed the same 680 rows across 22 pages. Cursor fingerprints include ledger timestamps, so token totals vary slightly between ingests.

Auto cursor polling saved 81.1% versus repeatedly returning history. It cost 2.3% more than selecting each new run by known ID. The cursor carries the continuation position even when a run spans pages. On the same profiler summaries, auto saved 18.5% versus compact JSON and 0.2% versus TOON. No accelerator was accessed for this replay.

## v0.4.0 per-core hotspots and comparisons

The release wheel ran offline against 56 archived Blackhole device exports. One header-only capture returned zero groups. The other 55 contained 39,796,066 events, 19,898,033 complete pairs and 362,460 device/processor/zone/coordinate groups across captures. For each group an independent pass over the timestamp fields accumulated end cycles minus start cycles and counted ends. We verified mean timings, ranks, peer counts, medians and ratios against those totals.

Fifteen baseline/candidate pairs from eight experiment directories were matched by trial suffix. For each pair we checked both zone and per-core comparisons against the independent totals. The two modes aligned 1,856 and 92,032 groups respectively. This validates the comparison calculations. The trials do not establish statistical significance for a kernel change.

Qwen3.8-Flash-Next token counts below cover the same eight highest-ranked rows and summary metadata in each format, including the final newline. The checkpoint tokenizer ran with tokenizers 0.22.2 and no added special tokens. Counts exclude requests, wrappers and tool descriptions.

| Reports | Compact JSON | Default TOON | Auto | TOON savings vs JSON |
|---|---:|---:|---:|---:|
| 55 per-core hotspot reports | 33,712 | 25,934 | 27,575 | 23.1% |
| 15 zone comparisons | 10,352 | 7,832 | 7,892 | 24.3% |
| 15 per-core comparisons | 10,997 | 8,033 | 8,607 | 27.0% |
| All 85 reports | 55,061 | 41,799 | 44,074 | 24.1% |

Prefer default TOON for these Qwen queries. Auto selects by UTF-8 byte length, which saved 20.0% in tokens versus compact JSON on this workload.

## v0.5.0 regression screening and measured layout selection

The release wheel replayed the same 56 Blackhole captures and 15 baseline/candidate pairs as v0.4. One header-only file returned no groups. The other 55 contained 39,796,066 events, 19,898,033 complete pairs and 362,460 per-core groups. For each pair we independently calculated mean time changes from integer start and end timestamp sums and call counts at 1350 MHz. The sets of flagged identities agreed exactly before limiting output.

At the default thresholds (at least 5% and 0.1 microseconds slower, minimum one call), 55 of 1,856 matched zone groups were flagged across seven pairs. At core granularity 4,072 of 92,032 matches were flagged across all 15 pairs. These are screening hits on workload variants. They do not establish statistical significance or a false-positive rate. For CI, target relevant zones and set thresholds and minimum calls using repeated control runs.

Response tokens using Qwen3.8-Flash-Next with tokenizers 0.22.2, including the final newline and excluding special tokens, tool definitions and prompts. Each report includes summary metadata and at most eight rows. Every selected response matched the minimum of five independently counted layouts.

| Reports | Compact JSON | TOON | Byte auto | Shared | Tokenizer |
|---|---:|---:|---:|---:|---:|
| 55 hotspots | 33,712 | 25,934 | 27,575 | 21,517 | 21,517 |
| 15 zone comparisons | 10,352 | 7,832 | 7,892 | 6,768 | 6,768 |
| 15 core comparisons | 10,997 | 8,033 | 8,607 | 7,183 | 7,183 |
| 15 zone regression checks | 4,007 | 3,300 | 3,255 | 2,910 | 2,846 |
| 15 core regression checks | 11,098 | 8,195 | 8,529 | 7,359 | 7,359 |
| Total | 70,166 | 53,294 | 55,858 | 45,737 | 45,673 |

The selector chose shared 106 times, JSON eight times and space once. It saved 34.9% versus compact JSON, 14.3% versus TOON and 18.2% versus byte auto. Most of the benefit came from factoring out repeated fields. Fixed --format shared was only 64 tokens above the minimum across all 115 reports and needs no tokenizer. On just the original 85 reports the measured layout used 35,468 tokens versus 41,799 with the previous TOON default.

## v0.6.0 calibrated tests

The release wheel replayed 56 archived Blackhole exports offline. One header-only file was rejected as empty. Across 55 populated files, per-core mean times for 362,460 groups matched independent timestamp sums over 19,898,033 paired zones.

The 15 baseline/candidate comparisons from v0.4 cover distinct changes or settings. Suffixes 1 and 2 are different kernel configurations. For each comparison we used the other six or seven baseline captures with the same suffix to exercise the calibration calculation. Those historical controls can span revisions. This is an arithmetic and output benchmark only. For a production decision collect dedicated, independent controls on a fixed build and repeat each pair under matched conditions.

We checked the control ranges, median floors, exceedances, minimum sample sizes and p-values independently for both zone and per-core selections. Of 93,432 group tests across 30 reports, 1,017 exceeded the threshold in the single observed pair. Every report returned insufficient_pairs. At alpha 0.05 these families required at least 12 independent pairs for zone analysis and 17 or 18 for per-core analysis to allow even one Holm rejection. No statistical verdict about the real kernel changes is possible from this archive.

Separate synthetic CLI checks used one group, three controls and an injected slowdown. Two pairs returned insufficient_pairs. Eight positive pairs returned regression and reversing them returned not_detected. These fixtures are excluded from the token measurements.

| Reports | Compact JSON | TOON | Byte auto | Shared | Tokenizer |
|---|---:|---:|---:|---:|---:|
| 30 calibration | 15,497 | 11,987 | 12,377 | 11,057 | 11,057 |
| 30 significance | 19,062 | 13,585 | 13,774 | 10,099 | 10,099 |
| Total | 34,559 | 25,572 | 26,151 | 21,156 | 21,156 |

Qwen3.8-Flash-Next with tokenizers 0.22.2 counted summary fields and the top eight rows, including the final newline and excluding special tokens, prompts and wrappers. Selection matched the minimum of five layouts on all 60 reports and saved 38.8% versus compact JSON and 17.3% versus TOON. Fixed --format shared matched the minimum in every report, including ties. These reports differ from the v0.5 workload.
