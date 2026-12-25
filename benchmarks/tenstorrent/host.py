"""Time host conversions in a device-isolated TT-NN environment."""
import argparse
import random
import time
from pathlib import Path

from metrics import stats, write


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="new CSV file")
    args = parser.parse_args()
    devices = Path("/dev/tenstorrent")
    if devices.exists() and any(devices.iterdir()):
        raise SystemExit("Hide Tenstorrent devices before running this host-only suite")
    import torch
    import ttnn

    rows = []
    torch.set_num_threads(1)
    torch.manual_seed(42)
    for m, n in [(1, 4096), (32, 4096), (127, 513), (512, 512), (1024, 1024)]:
        for dtype, dt in [
            (torch.bfloat16, ttnn.bfloat16),
            (torch.float32, ttnn.float32),
        ]:
            a = torch.randn((1, 1, m, n), dtype=dtype)
            row = ttnn.from_torch(a, dtype=dt, layout=ttnn.ROW_MAJOR_LAYOUT)
            tile = ttnn.from_torch(a, dtype=dt, layout=ttnn.TILE_LAYOUT)
            funcs = dict(
                from_row=lambda: ttnn.from_torch(
                    a, dtype=dt, layout=ttnn.ROW_MAJOR_LAYOUT
                ),
                from_tile=lambda: ttnn.from_torch(a, dtype=dt, layout=ttnn.TILE_LAYOUT),
                tilize=lambda: ttnn.to_layout(row, ttnn.TILE_LAYOUT),
                untilize=lambda: ttnn.to_layout(tile, ttnn.ROW_MAJOR_LAYOUT),
                to_torch_row=lambda: ttnn.to_torch(row),
                to_torch_tile=lambda: ttnn.to_torch(tile),
            )
            times = {k: [] for k in funcs}
            for k, f in funcs.items():
                value = f()
                if not k.startswith("to_torch"):
                    value = ttnn.to_torch(value)
                if not (
                    value.shape == a.shape
                    and value.dtype == a.dtype
                    and torch.equal(value, a)
                ):
                    raise ValueError(f"round trip failed: {k}")
            rng = random.Random(7)
            for i in range(60):
                keys = list(funcs)
                rng.shuffle(keys)
                for k in keys:
                    t = time.perf_counter_ns()
                    funcs[k]()
                    us = (time.perf_counter_ns() - t) / 1000
                    if i >= 9:
                        times[k].append(us)
            for k, v in times.items():
                rows.append(
                    dict(
                        operation=k,
                        dtype=str(dtype)[6:],
                        shape=f"1×1×{m}×{n}",
                        **stats(v),
                    )
                )
    # Native TT-NN diagnostics can appear on stdout even during process exit.
    with args.out.open("x", newline="", encoding="utf-8") as stream:
        write(rows, stream)


if __name__ == "__main__":
    main()
