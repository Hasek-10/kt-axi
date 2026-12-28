"""Policy comparisons for VERIFY275–278 runner logs and verified summaries."""
from collections import defaultdict
from .pressure import memory_pressure
import json
import math
from pathlib import Path
import re

LABELS = {
    "G": "greedy",
    "B": "last",
    "J": "host-8",
    "U": "device-8",
    "M": "device-32",
    "L": "host-full",
    "F": "device-full",
    "D": "device-12",
    "R": "copy-2",
    "S": "copy-3",
    "A": "phase-0-3",
    "H": "phase-4-7",
    "X": "reset-16",
    "Y": "reset-32",
    "Z": "reset-miss",
    "N": "reset-two-misses",
}
OVERRIDES = [set(x) for x in ("GB4RS", "GB4IJL", "GB4IRV")]
SUITES = OVERRIDES + [set(x) for x in ("GBJUKMLF", "GB1234567DKRS", "GBAHXYZNUMF")]


def metrics(lines):
    data = defaultdict(dict)
    meta = defaultdict(dict)
    pending = None
    for line in lines:
        match = re.search(
            r"(?:^|\s)(ALIGN|PARITY|SELECT|PROOFS|DEPTH|KT part=adaptive) (.+)$", line
        )
        if not match:
            continue
        tag, fields = match.groups()
        if tag == "ALIGN":
            if pending is not None:
                raise ValueError("ambiguous alignment")
            depth, elapsed = fields.split()
            pending = (int(depth), float(elapsed))
            continue
        if tag == "KT part=adaptive":
            x = dict(t.split("=", 1) for t in fields.split())
            f, a = x["fixture"], x["arm"]
            if x["eq"] != "yes" or a in data[f]:
                raise ValueError("failed or duplicate adaptive measurement")
            r = {k: int(x[k]) for k in ("ctx", "visible", "groups", "emitted", "n")}
            r.update({k: float(x[k]) for k in ("us", "ttft_ms", "cycle_us")})
            if "history_us" in x:
                r["history_us"] = float(x["history_us"])
            r["finish"] = x["finish"]
            data[f][a] = r
        else:
            f, a, *vals = fields.split()
            info = meta[f, a]
            if tag == "PARITY" and pending is not None:
                info["ALIGN"] = pending
                pending = None
            if tag in info:
                raise ValueError("duplicate " + tag)
            info[tag] = vals
    if pending is not None:
        raise ValueError("unpaired alignment")
    if set(meta) != {(f, a) for f in data for a in data[f]}:
        raise ValueError("incomplete measurement set")
    for (f, a), info in meta.items():
        r = data[f][a]
        if "ALIGN" in info:
            depth, elapsed = info["ALIGN"]
            if a in ("G", "B") or not 0 < depth < r["ctx"] or "history_us" in r:
                raise ValueError("invalid alignment")
            r.update(history_us=elapsed, aligned=depth)
        (sig,) = info["PARITY"]
        if not re.fullmatch("[a-f0-9]{64}", sig) or [sig] != meta[f, "G"]["PARITY"]:
            raise ValueError("output mismatch")
        width, count = map(int, info["SELECT"])
        if width != (1 if a == "G" else 3) or count != r["groups"]:
            raise ValueError("unexpected selected width or group count")
        r["width"] = width
        if a != "G":
            (proof,) = info["PROOFS"]
            if not re.fullmatch("[a-f0-9]{64}", proof):
                raise ValueError("invalid proposal hash")
            total, first, second, *rest = map(int, info["DEPTH"])
            if total != count:
                raise ValueError("depth count mismatch")
            r.update(first=first, second=second)
    return data


def _label(arm, suite, trial):
    if "J" in suite and "K" in suite and arm in "JKLUMF":
        pair = ("control", "variant")
        if trial == "verify275h":
            pair = ("host", "device")
        elif trial in ("verify276b", "verify276c"):
            pair = ("serial", "batch")
        elif trial == "verify277c":
            pair = ("base", "mixer")
        return (
            pair[int(arm in "UMF")]
            + "-"
            + dict(J="8", U="8", K="32", M="32", L="full", F="full")[arm]
        )
    if suite in OVERRIDES and arm not in ("G", "B", "4"):
        return "override-" + arm
    if arm.isdecimal():
        return "device-" + arm
    if arm == "K":
        return "host-32" if "J" in suite else "device-16"
    return LABELS[arm]


def policies(
    paths,
    op="policies",
    *,
    by="workload",
    width=None,
    objective="throughput",
    verified=False,
    memory_plans=None,
):
    if (
        op not in ("policies", "history-depth", "acceptance", "recommend")
        or by not in ("workload", "fixture", "position")
        or objective not in ("throughput", "request-latency")
    ):
        raise ValueError("invalid policy query")
    if width not in (None, 1, 3):
        raise ValueError("policy archive supports widths 1 and 3")
    measurements = []
    count = groups = 0
    seen = set()
    for path in map(Path, paths):
        if path.stem in seen:
            raise ValueError("duplicate trial")
        seen.add(path.stem)
        with path.open() as stream:
            if path.suffix == ".json":
                if not verified:
                    raise ValueError(
                        "summary JSON needs external parity attestation via --verified"
                    )
                data = json.load(stream)
            else:
                data = metrics(stream)
        if not isinstance(data, dict) or not data:
            raise ValueError("empty policy archive")
        if not all(
            isinstance(v, dict) and all(isinstance(x, dict) for x in v.values())
            for v in data.values()
        ):
            raise ValueError("invalid arm table")
        suite = set(next(iter(data.values())))
        if suite not in SUITES:
            raise ValueError("unknown or incomplete history policy suite")
        pressure = {}
        if memory_plans is not None:
            plans = memory_plans[path.stem]
            if set(plans) != suite:
                raise ValueError("need a memory plan for each arm")
            for arm, plan in plans.items():
                result = memory_pressure(plan, limit=len(plan))
                pressure[arm] = result
        buckets = defaultdict(lambda: defaultdict(list))
        for f, arms in data.items():
            if set(arms) != suite:
                raise ValueError("unpaired policy arms")
            base = arms["G"]
            key = f if by == "fixture" else f.rstrip("0123456789")
            for arm, r in arms.items():
                if any(
                    r.get(k) != base.get(k) for k in ("ctx", "visible", "n", "finish")
                ):
                    raise ValueError("fixture mismatch")
                if (
                    any(
                        not isinstance(r[k], int) or isinstance(r[k], bool) or r[k] < 0
                        for k in ("ctx", "visible", "n", "groups", "emitted")
                    )
                    or r["visible"] < 2
                ):
                    raise ValueError("invalid counts")
                if (
                    any(
                        type(r[k]) not in (float, int)
                        or not math.isfinite(r[k])
                        or r[k] < 0
                        for k in ("us", "ttft_ms", "cycle_us")
                    )
                    or r["us"] == 0
                ):
                    raise ValueError("invalid timing")
                if "history_us" in r and (
                    type(r["history_us"]) not in (int, float)
                    or not 0 <= r["history_us"] <= r["us"]
                ):
                    raise ValueError("invalid history time")
                g = r["groups"]
                w = 1 if arm == "G" else 3
                if r.get("width", w) != w or (w == 1) != (g == 0):
                    raise ValueError("invalid verifier width")
                first, second = (r["first"], r["second"]) if g else (0, 0)
                if (
                    not isinstance(first, int)
                    or isinstance(first, bool)
                    or not isinstance(second, int)
                    or isinstance(second, bool)
                    or not 0 <= second <= first <= g
                    or g + first + second != r["emitted"]
                    or r.get("total", g) != g
                ):
                    raise ValueError("invalid acceptance counts")
                count += 1
                groups += g
                buckets[key][arm].append(dict(r, first=first, second=second))
        for key, arms in sorted(buckets.items()):
            rows = []
            for arm, runs in sorted(arms.items()):
                w = 1 if arm == "G" else 3
                if width and width != w:
                    continue
                if op == "acceptance" and w == 1:
                    continue

                def total(k):
                    return sum(r[k] for r in runs)

                n = len(runs)
                us = total("us")
                t = total("visible") - n
                g = total("groups")
                first = total("first")
                second = total("second")
                label = _label(arm, suite, path.stem)
                depth = (
                    label.split("-")[-1]
                    if label.startswith(
                        (
                            "host-",
                            "device-",
                            "serial-",
                            "batch-",
                            "base-",
                            "mixer-",
                            "control-",
                            "variant-",
                        )
                    )
                    else "0"
                    if arm == "B"
                    else None
                )
                if label.startswith("override-"):
                    depth = "4" if key.startswith("story") else "0"
                if op == "history-depth" and (
                    depth is None or label.startswith("override-")
                ):
                    continue
                if depth and any(
                    "aligned" in r
                    and r["aligned"]
                    != (r["ctx"] - 1 if depth == "full" else int(depth))
                    for r in runs
                ):
                    raise ValueError("alignment depth mismatch")
                cycle = sum(r["cycle_us"] * r["groups"] for r in runs)
                row = dict(
                    trial=path.stem,
                    workload=key,
                    arm=arm,
                    policy=label,
                    width=w,
                    history_rows=depth,
                    requests=n,
                    groups=g,
                    first=first,
                    second=second,
                    first_rate=round(first / g, 6) if g else None,
                    second_given_first=round(second / first, 6) if first else None,
                )
                if op != "acceptance":
                    row.update(
                        committed_tok_s=t * 1e6 / us,
                        ttft_ms=total("ttft_ms") / n,
                        history_ms=total("history_us") / n / 1000
                        if all("history_us" in r for r in runs)
                        else None,
                        request_ms=(total("ttft_ms") + us / 1000) / n,
                        cycle_ms=cycle / n / 1000 if g else None,
                        noncycle_ms=(us - cycle) / n / 1000 if g else None,
                    )
                if pressure:
                    report = pressure[arm]
                    row.update(
                        memory_ok=not bool(report["failed"]),
                        min_headroom=min(x["headroom"] for x in report["memory"]),
                    )
                rows.append(row)
            if op == "recommend":
                if len(rows) < 2:
                    raise ValueError("need at least two policies")
                rows = [x for x in rows if x.get("memory_ok", True)]
                if not rows:
                    raise ValueError("no feasible policy")
                score = (
                    (lambda x: x["request_ms"])
                    if objective == "request-latency"
                    else (lambda x: -x["committed_tok_s"])
                )
                rows = [min(rows, key=lambda r: (score(r), r["width"]))]
            for row in rows:
                for field in (
                    "committed_tok_s",
                    "ttft_ms",
                    "history_ms",
                    "request_ms",
                    "cycle_ms",
                    "noncycle_ms",
                ):
                    if row.get(field) is not None:
                        row[field] = round(row[field], 4)
            measurements.extend(rows)
    if not measurements:
        raise ValueError("no matching policies")
    return dict(
        input_requests=count,
        input_groups=groups,
        selection=objective if op == "recommend" else op,
        measurements=measurements,
    )
