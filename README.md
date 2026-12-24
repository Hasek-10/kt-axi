# kt-axi

A small Python toolkit for kernel benchmarks. Summarize noisy logs, serialize trusted runners, and check whether a speedup survives paired measurements. Commands emit compact [TOON](https://toonformat.dev/reference/spec) on stdout. Put `--json` before the command for structured JSON. Both formats use stdout for errors.

[Token benchmark](benchmarks/README.md) · Five accelerator logs, three queries each. With the same four selected fields, the TOON responses used 41.2% fewer tokens in total than compact JSON. A hand-written awk projection was smaller still.

Python 3.10 or newer on Linux. No runtime dependencies. No accelerator required to analyze existing logs.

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
