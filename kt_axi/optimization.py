"""Offline replay of marked spans. Times in microseconds."""
import json
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from .scenario import scenario, check_direction, forecast
from .provenance import provenance, read_records
from .trace import read, finish, durations, number

TAGS = ("runtime", "forge_op", "ttnn_op", "kernel", "collective")


def annotate(groups, paths):
    """Join independently emitted labels and counters on explicit span keys."""
    spans = {
        (name, index, s["id"]): s
        for (name, index), (_, order) in groups.items()
        for s, _, _ in order
    }
    for path in paths:
        with Path(path).open() as stream:
            for line in stream:
                r = json.loads(line)
                if not isinstance(r, dict):
                    raise ValueError("expected annotation object")
                key = r.pop("fixture"), r.pop("group"), r.pop("id")
                if (
                    key not in spans
                    or not isinstance(key[1], int)
                    or isinstance(key[1], bool)
                ):
                    raise ValueError("unmatched annotation")
                if (
                    not r
                    or r.keys() - set((*TAGS, "flops", "dram_bytes", "link_bytes"))
                    or r.keys() & spans[key].keys()
                ):
                    raise ValueError("duplicate or invalid annotation")
                spans[key].update(r)


def optimize(
    path,
    op="opportunities",
    *,
    by=None,
    stage=None,
    faster=20,
    tflops=None,
    dram_gbs=None,
    link_gbs=None,
    limit=8,
    fixture=None,
    group=None,
    annotations=(),
    changes=None,
    paired_savings_us=None,
    calibration=None,
    context=None,
    scheduler=None,
    cold=None,
    coverage=0.9,
    horizon=1,
    compiler=None,
    dispatch=None,
):
    groups = read(
        Path(path),
        SimpleNamespace(chips="all", fixture=fixture, group=group, rows=None),
    )
    if annotations:
        if compiler is not None or dispatch is not None:
            raise ValueError("use native span identifiers for dispatch correlation")
        annotate(groups, annotations)
    if limit < 1:
        raise ValueError("positive limit required")
    if op not in (
        "opportunities",
        "simulate",
        "scenario",
        "bottlenecks",
        "imbalance",
        "correlate",
        "roofline",
    ):
        raise ValueError("unknown optimization")
    replay = op in ("opportunities", "simulate", "bottlenecks")
    meta = dict(groups=len(groups))
    if compiler is not None or dispatch is not None:
        if op != "correlate" or not compiler or not dispatch:
            raise ValueError("correlation needs compiler and dispatch files together")
        meta.update(provenance(groups, compiler, dispatch))
    if replay or op in ("imbalance", "scenario"):
        groups = {
            k: v for k, v in groups.items() if v[0].get("source") != "host-bracket-only"
        }
        if not groups:
            raise ValueError("need aligned groups")
        bounds = [
            g.get("relative_error_us")
            for g, _ in groups.values()
            if len({s["chip"] for s in g["spans"]}) > 1
        ]
        meta.update(
            aligned=len(groups),
            max_relative_error_us=max(bounds)
            if bounds and None not in bounds
            else None,
            unknown_clock_bounds=bounds.count(None),
        )
    if op == "scenario":
        if isinstance(changes, (str, Path)):
            changes = json.loads(Path(changes).read_text())
        report = scenario(groups, changes, limit)
        if calibration is not None:
            if paired_savings_us is not None:
                raise ValueError("choose one calibration source")
            if isinstance(calibration, (str, Path)):
                calibration = read_records(calibration)
            report.update(
                forecast(
                    report["saved_us"],
                    calibration,
                    context=context,
                    scheduler=scheduler,
                    cold=cold,
                    coverage=coverage,
                    horizon=horizon,
                )
            )
        elif paired_savings_us is not None:
            report.update(check_direction(report["saved_us"], paired_savings_us))
        else:
            report["direction_check"] = "uncalibrated"
        report.setdefault("decision", "abstain")
        return dict(**meta, **report)
    rows = []
    if replay:
        by = by or "stage"
        if by not in ("stage", "layer") or not 0 < faster <= 100:
            raise ValueError("require stage/layer and 0 < faster <= 100")
        if op == "simulate" and (not stage or by != "stage"):
            raise ValueError("specify a stage")
        fraction = faster / 100 if op == "simulate" else 1
        savings = defaultdict(float)
        lane = defaultdict(float)
        baseline = sum(durations(o) for _, o in groups.values())
        committed = (
            sum(g.get("committed", 0) for g, _ in groups.values())
            if all("committed" in g for g, _ in groups.values())
            else None
        )
        for _, order in groups.values():
            for s, _, _ in order:
                lane[s[by]] += s["end"] - s["start"]
            for key in sorted({s[by] for s, _, _ in order}):
                if op != "simulate" or key == stage:
                    savings[key] += max(
                        0, durations(order) - finish(order, key, fraction, by)
                    )
        if not savings:
            raise ValueError("stage not observed")
        meta.update(
            model="fixed gaps and commits, independent reductions",
            duration_cut_pct=100 * fraction,
            measured_us=round(baseline, 5),
            observed_window_tok_s=round(1e6 * committed / baseline, 3)
            if committed
            else None,
        )
        for key, delta in sorted(savings.items(), key=lambda x: -x[1]):
            projected = baseline - delta
            rows.append(
                {
                    by: key,
                    "lane_us": round(lane[key], 5),
                    "saved_us": round(delta, 5),
                    "saved_pct": round(delta * 100 / baseline, 4),
                    "modeled_us": round(projected, 5),
                    "modeled_window_tok_s": round(committed * 1e6 / projected, 3)
                    if committed and projected > 0
                    else None,
                }
            )
    elif op == "imbalance":
        by = by or "chip"
        if by not in ("chip", "core"):
            raise ValueError("choose chip or core")
        for (name, index), (g, order) in groups.items():
            lanes = defaultdict(lambda: [0, 0, 0])
            for s, _, _ in order:
                if s["chip"] == "host":
                    continue
                key = s["chip"] if by == "chip" else s["chip"] + "/" + s["core"]
                v = lanes[key]
                v[0] = max(v[0], s["end"])
                if s["kind"] == "wait":
                    v[1] += s["end"] - s["start"]
                    if s.get("collective") or s.get("until"):
                        v[2] += s["end"] - s["start"]
            if not lanes:
                continue
            first = min(x[0] for x in lanes.values())
            for k, (end, wait, sync) in lanes.items():
                rows.append(
                    dict(
                        fixture=name,
                        group=index,
                        lane=k,
                        end_us=end,
                        lag_us=round(end - first, 5),
                        wait_lane_us=round(wait, 5),
                        sync_wait_lane_us=round(sync, 5),
                    )
                )
        rows.sort(key=lambda r: (-r["lag_us"], -r["sync_wait_lane_us"]))
    elif op == "correlate":
        by = by or "path"
        if by not in (*TAGS, "path", "layer", "stage"):
            raise ValueError("unknown correlation dimension")
        keys = TAGS if by == "path" else (by,)
        counts = defaultdict(lambda: [0, 0])
        missing = 0
        for _, order in groups.values():
            for s, _, _ in order:
                if not any(s.get(k) for k in TAGS):
                    missing += 1
                if any(
                    k in s and (not isinstance(s[k], str) or not s[k]) for k in TAGS
                ):
                    raise ValueError("invalid span label")
                key = tuple(s.get(k) for k in keys)
                counts[key][0] += 1
                counts[key][1] += s["end"] - s["start"]
        meta.update(untagged=missing)
        rows = [
            dict(zip(keys, k), spans=n, lane_us=round(t, 5))
            for k, (n, t) in sorted(counts.items(), key=lambda x: -x[1][1])
        ]
    else:
        ceilings = (tflops, dram_gbs, link_gbs)
        if not all(number(x) and x > 0 for x in ceilings):
            raise ValueError("supply positive sustainable ceilings")
        skipped = 0
        for (name, index), (_, order) in groups.items():
            for s, _, _ in order:
                costs = [s.get(k) for k in ("flops", "dram_bytes", "link_bytes")]
                if all(v is None for v in costs):
                    skipped += 1
                    continue
                if not all(number(v) for v in costs) or not any(costs):
                    raise ValueError("incomplete or invalid counters")
                floors = dict(
                    compute=costs[0] / (1e6 * tflops),
                    dram=costs[1] / (1000 * dram_gbs),
                    link=costs[2] / (1000 * link_gbs),
                )
                floor = max(floors.values())
                elapsed = s["end"] - s["start"]
                rows.append(
                    dict(
                        fixture=name,
                        group=index,
                        span=s["id"],
                        stage=s["stage"],
                        limiter="+".join(k for k, v in floors.items() if v == floor),
                        measured_us=elapsed,
                        **{k + "_us": round(v, 6) for k, v in floors.items()},
                        below_floor=elapsed < floor,
                        headroom_us=round(max(0, elapsed - floor), 6),
                    )
                )
        if not rows:
            raise ValueError("no spans with counters")
        rows.sort(key=lambda r: -r["headroom_us"])
        meta.update(skipped=skipped, model="perfect overlap, sustainable rates")
    return dict(**meta, matched=len(rows), analysis=rows[:limit])
