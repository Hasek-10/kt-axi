"""Replay archived policy suites with optional TT-NN host-only hook smoke test."""
import argparse
import json
from pathlib import Path
from kt_axi.api import policies, DispatchRecorder


def smoke():
    if any(Path("/dev/tenstorrent").glob("[0-9]*")):
        raise ValueError("use a device-isolated worker")
    import os

    os.environ["TTNN_CONFIG_OVERRIDES"] = json.dumps(
        {"enable_fast_runtime_mode": False}
    )
    import torch
    import ttnn
    import ttnn.decorators as decorators

    torch.set_num_threads(1)
    seen = []

    def observe(op, args, kw):
        seen.append(op.python_fully_qualified_name)
        return None

    capture = DispatchRecorder("host", "smoke", [])
    x = torch.arange(1024, dtype=torch.float32).reshape(32, 32)
    with capture.ttnn_hooks(decorators, observe):
        y = ttnn.from_torch(x, dtype=ttnn.float32, layout=ttnn.ROW_MAJOR_LAYOUT)
        z = ttnn.to_layout(y, ttnn.TILE_LAYOUT)
        result = ttnn.to_torch(z)
    if not torch.equal(x, result) or not seen:
        raise ValueError(f"TT-NN callbacks={seen}, exact={torch.equal(x,result)}")
    print(json.dumps(dict(host_hooks=seen, device_dispatches=0)))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("directory", type=Path)
    p.add_argument("--host-hooks", action="store_true")
    args = p.parse_args()
    for label in (
        "275h",
        "276b",
        "276c",
        "277c",
        "277d",
        "277e",
        "278a",
        "278b",
        "278c",
    ):
        path = args.directory / f"verify{label}.txt"
        if not path.with_suffix(".done").read_text().strip() == "0":
            raise ValueError("runner failed")
        report = policies([path], "recommend", objective="request-latency")
        best = policies([path], "recommend", width=3)
        print(
            json.dumps(
                dict(
                    trial=label,
                    requests=report["input_requests"],
                    groups=report["input_groups"],
                    fastest_requests=[x["arm"] for x in report["measurements"]],
                    best_mtp=[
                        (x["arm"], x["committed_tok_s"]) for x in best["measurements"]
                    ],
                )
            ),
            flush=True,
        )
    if args.host_hooks:
        smoke()
