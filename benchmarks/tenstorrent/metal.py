"""Analyze raw Blackhole device CSVs in argument order without accessing devices."""
import argparse
import statistics
import time
from collections import defaultdict
from pathlib import Path

from kt_axi.blackhole import _scan

from metrics import stats, write


def summarize(device):
    groups = defaultdict(list)
    for row in device:
        groups[row["zone"], row["risc"]].append(row)
    return [
        dict(
            zone=name,
            risc=risc,
            **stats([x["mean_us"] for x in rows]),
            calls=sum(x["calls"] for x in rows),
        )
        for (name, risc), rows in sorted(groups.items())
    ]


def matched(device, pairs):
    grouped = defaultdict(dict)
    for r in device:
        grouped[r["zone"], r["risc"]][r["file"]] = r["mean_us"]
    for (zone, risc), means in sorted(grouped.items()):
        if not all(means.get(a, 0) > 0 and b in means for a, b in pairs):
            continue
        changes = [100 * (means[b] / means[a] - 1) for a, b in pairs]
        yield dict(
            zone=zone,
            risc=risc,
            x1_us=statistics.median(means[a] for a, b in pairs),
            x2_us=statistics.median(means[b] for a, b in pairs),
            paired_pct=round(statistics.median(changes), 2),
            lower=sum(v < 0 for v in changes),
            pairs=len(changes),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument(
        "--out", type=Path, required=True, help="new directory for summary CSVs"
    )
    parser.add_argument(
        "--pair",
        nargs=2,
        type=int,
        action="append",
        help="one-based X1 X2 indices, repeatable",
    )
    args = parser.parse_args()
    indices = [i for pair in args.pair or [] for i in pair]
    if len(set(indices)) != len(indices) or any(
        i < 1 or i > len(args.files) for i in indices
    ):
        parser.error("pairs need distinct, in-range file indices")
    if len({f.resolve() for f in args.files}) != len(args.files):
        parser.error("duplicate input")
    scans = []
    device = []
    for i, p in enumerate(args.files, 1):
        start = time.perf_counter()
        with p.open(encoding="utf-8-sig", newline="") as f:
            info, groups = _scan(f, None, None, None, 8, False)
        elapsed = time.perf_counter() - start
        if info["unmatched_starts"] or info["unmatched_ends"]:
            parser.error(f"incomplete zone pairs in file {i}")
        mhz = info["mhz"]
        scans.append(
            dict(
                file=i,
                MB=round(p.stat().st_size / 1e6, 3),
                events=info["events"],
                seconds=round(elapsed, 5),
                MHz=mhz,
                pairs=info["pairs"],
                groups=len(groups),
            )
        )
        totals = defaultdict(lambda: [0, 0, 0])
        for (_, risc, name), (n, t, peak) in groups.items():
            row = totals[name, risc]
            row[0] += n
            row[1] += t
            row[2] = max(row[2], peak)
        for (name, risc), (n, t, peak) in sorted(totals.items()):
            device.append(
                dict(
                    zone=name,
                    file=i,
                    risc=risc,
                    calls=n,
                    mean_us=round(t / n / mhz, 5),
                    peak_us=round(peak / mhz, 5),
                )
            )
    if not device:
        parser.error("no complete events")
    tables = dict(scan=scans, metal_by_file=device, metal=summarize(device))
    if args.pair:
        tables["matched"] = list(matched(device, args.pair))
        if not tables["matched"]:
            parser.error("no comparable groups")
    args.out.mkdir()
    for name, rows in tables.items():
        with (args.out / (name + ".csv")).open("w", newline="") as stream:
            write(rows, stream)


if __name__ == "__main__":
    main()
