# Tenstorrent operation benchmarks

[Download the interactive report](https://github.com/Hasek-10/kt-axi/releases/download/v0.7.0/Tenstorrent.html) or run `python3 report.py` in this directory to build it from the CSVs. Open Tenstorrent.html locally. It has no external runtime dependencies. Filter by operation and click a column to sort.

The three suites measure different parts of a workload. Compiler time, host layout conversion and accelerator zone time cannot be compared as equivalent operations.

| Suite | Scope | Selected result |
|---|---|---|
| [TT-Metalium](results/metal.csv) | 56 archived Blackhole device profiles | On TRISC_1, recurrence fell 41.36% across matched settings while gated normalization increased 22.30%. |
| [TT-NN](results/ttnn.csv) | 60 CPU-only conversions | A 1024 × 1024 BF16 Torch tensor took 119.77 µs to import tiled and 37.37 µs row-major. |
| [TT-Forge compiler](results/forge.csv) | 90 TT-MLIR lowering cases | A 128 × 128 BF16 matmul took 6.32 ms to lower for a mock Blackhole target. |

Data collected December 25, 2026. Median is the midpoint for even sample counts. P95 uses nearest rank and equals the maximum below 20 observations. The tables preserve the original study. The v0.7.0 release check repeated all three suites, including exact tensor round trips and verification of emitted compiler operations. The two device timing CSVs matched the replay byte for byte. Host and compiler times vary between runs.

## TT-Metalium device profiles

Install kt-axi, then run the following from this directory with your own [TT-Metalium](https://github.com/tenstorrent/tt-metal) profile_log_device.csv exports. Use a new output directory. The optional pair indices are one-based positions in the supplied file list.

```sh
python3 metal.py --out replay baseline.csv candidate.csv --pair 1 2
```

The reader pairs zone boundaries and converts inclusive cycles using each file's clock. It rejects unmatched boundaries. The archived profiles ran at 1,350 MHz. One header-only export returned no events. The [scan table](results/scan.csv) covers 39,796,066 events and 19,898,033 pairs in 6.48 GB. Reading and aggregating the files once took 50.35 seconds with kt-axi 0.6.0 at idle priority. Storage cache state was uncontrolled.

[Per-capture results](results/metal_by_file.csv) pool cycles and calls across devices and cores within each processor and named zone. Mean and peak are microseconds. [Zone results](results/metal.csv) summarize the distribution of file means with equal weight per file. Here n counts captures. Different processor lanes and nested intervals overlap. The fused regions are custom kernel timings, not isolated stock TT-NN calls.

[Matched results](results/matched.csv) show six GDN phases on three TRISC lanes. The baseline X1/X2 file pairs were 3/4, 19/20, 32/33, 40/41, 44/45, 49/50 and 55/56. The paired percentage is the median within-pair percentage change. Lower counts the pairs where X2 took less time. The two settings span seven historical contexts, so these observations alone do not establish a model speedup. The runner outputs all comparable groups. The published selection covers the six named phases. Raw captures and source paths remain private.

## TT-NN host operations

Use an environment with TT-NN and PyTorch installed and Tenstorrent devices hidden. The runner refuses visible device nodes. Use a new CSV filename so native runtime diagnostics remain separate.

```sh
OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 python3 host.py --out host.csv
```

On a Ryzen 7 9700X the host study used Python 3.12, Torch 2.11.0+cpu and a local TT-NN build (distribution 0.1.dev30692). For each of five shapes and two dtypes, the runner checks exact values, shape and dtype outside the timed region, then measures six operations in shuffled order for nine warmups and 51 samples. Times in µs include Python result creation and release. Row-major conversion can share storage. These timings exclude PCIe transfers and accelerator execution.

## TT-Forge compiler component

[TT-Forge](https://github.com/tenstorrent/tt-forge) includes the TT-MLIR compiler. This suite uses the standalone [Tenstorrent ttmlir wheel](https://pypi.eng.aws.tenstorrent.com/ttmlir/) 0.9.0.dev20260223 for CPython 3.12 on Linux x86-64. Run in an environment with that wheel installed.

```sh
python3 forge.py > lowering.csv
```

The test uses 15 BF16 operations or fragments, three input shapes and two mock targets (Blackhole and Wormhole B0). It measures 31 shuffled rounds after five warmups on an Intel Core i7-7700K. Median, p95, low and high are **milliseconds** for TTIR to TT-NN lowering. Parse time is reported separately in µs. Each case uses a new single-threaded MLIR context and verifies the module. The expected lowered sequence excludes deallocations. Matmul uses M × K and K × K. The attention fragment is matmul, softmax, matmul. The MLP chains four matmuls and three add/SiLU pairs. Framework capture, TT-XLA, model inference and numerical hardware execution are outside this measurement.

## Trace stages and output overhead

[Stage timings](results/stages.csv) are µs across five measured four-row Qwen verification runs per arm. A uses inline draft advance and B changes prefix reading and buffering. Each replay summary averages 30 samples. Total and component stages overlap. [Query timings](results/kt.csv) use kt-axi 0.6.0 on the same host as TT-NN. Query, shared formatting and exact selection times were measured separately. The full ledger has 680 measurements, the cursor returns 68 new rows, and cached analysis uses pre-parsed profiles. Token counts include the final newline and exclude prompts and special tokens.

### v0.7.0 output validation

The release wheel replayed the four-field projection (run, part, us, eq) with the Qwen3.8-Flash-Next tokenizer. Rendering medians cover 31 calls after four warmups, excluding tokenizer loading. The new default preserves TOON for fewer than 16 displayed rows. On small pages explicit tokenizer selection can save more tokens.

| Rows | Default | Default tokens | TOON tokens | Minimum tokens | Default µs | Selection µs |
|---:|---|---:|---:|---:|---:|---:|
| 1 | TOON | 50 | 50 | 46 | 4.49 | 164.94 |
| 8 | TOON | 176 | 176 | 114 | 21.43 | 536.37 |
| 15 | TOON | 345 | 345 | 220 | 39.36 | 978.46 |
| 16 | Shared | 235 | 369 | 235 | 51.82 | 1,036.18 |
| 68 | Shared | 778 | 1,307 | 778 | 192.86 | 3,867.73 |
| 680 | Shared | 11,406 | 12,699 | 11,406 | 1,826.28 | 44,831.96 |

## Accelerator timing and calibration

See the [four-chip validation](accelerator.md) for real dispatch correlation, host affinity and independent process calibration.
