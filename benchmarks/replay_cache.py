"""Check cached summaries against a fresh scan and count offline Qwen tokens."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from kt_axi.api import hotspots, zones
from kt_axi.profile_cache import CachedProfile
from kt_axi.output import load_counter, compact, select_output


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("tokenizer", type=Path)
    args = p.parse_args()
    count = load_counter(args.tokenizer)
    files = sorted(args.root.rglob("profile_log_device.csv"))
    if not files:
        raise ValueError("no profiles")
    elapsed = [0.0, 0.0, 0.0]
    tokens = dict(json=0, default=0, selected=0)
    pairs = 0
    with TemporaryDirectory() as work:
        for path in files:
            docs = []
            for i, op in enumerate((zones, hotspots, zones)):
                start = perf_counter()
                with path.open(encoding="utf-8-sig", newline="") as f:
                    docs.append(op(f if i == 0 else CachedProfile(f, work)))
                elapsed[i] += perf_counter() - start
            if docs[0] != docs[2] or docs[0]["pairs"] != docs[1]["pairs"]:
                raise ValueError(f"cache mismatch {path.name}")
            pairs += docs[0]["pairs"]
            for doc in docs[:2]:
                tokens["json"] += count(json.dumps(doc, separators=(",", ":")) + "\n")
                tokens["default"] += count(compact(doc) + "\n")
                tokens["selected"] += select_output(doc, count)[2]
    print(
        json.dumps(
            dict(
                files=len(files),
                pairs=pairs,
                tokens=tokens,
                seconds=dict(
                    zip(("zones", "populate_hotspots", "cached_zones"), elapsed)
                ),
            )
        )
    )


if __name__ == "__main__":
    main()
