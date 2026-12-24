# Token benchmark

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
