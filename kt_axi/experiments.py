"""Measured resident-width runs and immutable experiment records."""
from collections import defaultdict
import hashlib
import json
import math
from .ledger import checked_id

CONTEXT = ("workload", "build", "hardware", "model", "config")
IDENTITY = (*CONTEXT, "fixture", "kernel", "width")


def fingerprint(record, fields=IDENTITY):
    payload = json.dumps(
        {k: record[k] for k in fields},
        sort_keys=True,
        allow_nan=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def normalize(raw):
    r = {
        k: raw[k]
        for k in (
            *IDENTITY,
            "run",
            "trial",
            "elapsed_us",
            "tokens",
            "groups",
            "accepted",
            "output",
            "reference",
        )
    }
    checked_id(r["run"])
    for k in (*CONTEXT, "fixture", "kernel", "trial", "output", "reference"):
        if not isinstance(r[k], str) or not r[k].strip():
            raise ValueError(f"missing {k}")
    for k in ("width", "tokens", "groups", "accepted"):
        if (
            not isinstance(r[k], int)
            or isinstance(r[k], bool)
            or r[k] < int(k in ("width", "tokens"))
        ):
            raise ValueError(f"invalid {k}")
    w, g, a = r["width"], r["groups"], r["accepted"]
    t = r["elapsed_us"]
    if type(t) not in (float, int) or not math.isfinite(t) or t <= 0:
        raise ValueError("invalid elapsed_us")
    if (w == 1) != (g == 0) or a > (w - 1) * g:
        raise ValueError("invalid resident group counts")
    for key in ("cycle_us", "replay_us"):
        if key in raw:
            v = raw[key]
            if type(v) not in (int, float) or not math.isfinite(v) or v < 0:
                raise ValueError("invalid duration")
            r[key] = v
    if "prefixes" in raw:
        p = raw["prefixes"]
        if (
            not isinstance(p, list)
            or len(p) != g
            or any(
                not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < w
                for i in p
            )
            or sum(p) != a
        ):
            raise ValueError("invalid prefix counts")
        r["prefixes"] = p
    reason = raw.get("reason", "")
    if not isinstance(reason, str):
        raise ValueError("invalid rejection reason")
    if r["output"] != r["reference"]:
        reason = "output mismatch"
    return dict(
        r,
        reason=reason,
        fingerprint=fingerprint(r),
        committed_tok_s=1e6 * r["tokens"] / t,
    )


def resident_runs(data, *, trial, build, hardware, model, config, verified=False):
    """Import VERIFY271-style pooled summaries. Verification is external."""
    for fixture, modes in data.items():
        base = modes["G"]
        for mode in ("G", "2", "3", "4"):
            x = modes[mode]
            if (x["ctx"], x["n"], x["visible"]) != (
                base["ctx"],
                base["n"],
                base["visible"],
            ):
                raise ValueError("unmatched fixture")
            yield dict(
                run=f"{trial}.{fixture}.{mode}",
                fixture=fixture,
                workload=fixture.rstrip("0123456789"),
                trial=trial,
                build=build,
                hardware=hardware,
                model=model,
                config=config,
                kernel="resident",
                width=1 if mode == "G" else int(mode),
                elapsed_us=x["us"],
                tokens=x["visible"] - 1,
                groups=x["groups"],
                accepted=x["emitted"] - x["groups"],
                cycle_us=x["cycle_us"],
                replay_us=x.get("replay", 0) if mode == "G" else x["replay"],
                output=fixture,
                reference=fixture,
                reason="" if verified else "unverified archive",
            )


def decode(records, op="widths", *, by="workload"):
    if op not in ("widths", "recommend", "acceptance", "efficiency"):
        raise ValueError("unknown decode operation")
    if by not in ("workload", "fixture") and not (
        op == "acceptance" and by == "position"
    ):
        raise ValueError("invalid grouping")
    buckets = defaultdict(lambda: defaultdict(dict))
    ids = set()
    for raw in records:
        r = normalize(raw)
        if r["run"] in ids:
            raise ValueError("duplicate run")
        ids.add(r["run"])
        key = (r["workload"], r["fixture"] if by == "fixture" else "")
        slot = buckets[key][r["width"]]
        pair = r["fixture"], r["trial"]
        if pair in slot:
            raise ValueError("duplicate fixture/trial/width")
        slot[pair] = r
    if not buckets:
        raise ValueError("empty experiment")
    rows = []
    for (workload, fixture), widths in sorted(buckets.items()):
        base = widths.get(1, {})
        if op == "recommend" and (not base or len(widths) < 2):
            raise ValueError("need greedy and resident measurements")
        contexts = {
            fingerprint(r, CONTEXT)
            for samples in widths.values()
            for r in samples.values()
        }
        if len(contexts) != 1:
            raise ValueError("mixed experiment contexts")
        stats = []
        if len(widths) > 1 and not base:
            raise ValueError("multiple widths require a greedy control")
        for w, samples in sorted(widths.items()):
            if len({r["kernel"] for r in samples.values()}) != 1:
                raise ValueError("mixed kernels for one width")
            if base and (
                samples.keys() != base.keys()
                or any(
                    (r["reference"], r["tokens"])
                    != (base[k]["reference"], base[k]["tokens"])
                    for k, r in samples.items()
                )
            ):
                raise ValueError("unpaired outputs or trials")
            runs = list(samples.values())
            if any(r["reason"] for r in runs):
                raise ValueError("rejected or unverified run")

            def total(k):
                return sum(r[k] for r in runs)

            g, a, t, n = map(total, ("groups", "accepted", "elapsed_us", "tokens"))
            label = dict(workload=workload, fixture=fixture, width=w)
            if op == "acceptance":
                if not g:
                    continue
                if any("prefixes" not in r for r in runs):
                    raise ValueError("position analysis needs measured prefixes")
                prefixes = [p for r in runs for p in r["prefixes"]]
                for pos in range(1, w):
                    hit = sum(p >= pos for p in prefixes)
                    rows.append(
                        dict(
                            **label,
                            position=pos,
                            accepted=hit,
                            groups=g,
                            rate=round(hit / g, 6),
                            rejected_here=sum(p == pos - 1 for p in prefixes),
                        )
                    )
                continue
            if w == 1:
                greedy = n * 1e6 / t
            rate = n * 1e6 / t
            # Hold tail, handback, and non-visible token costs fixed.
            threshold = (
                (greedy * t / 1e6 - (n - a)) / (g * (w - 1)) if g and base else None
            )
            stats.append(
                dict(
                    **label,
                    runs=len(runs),
                    tokens=n,
                    groups=g,
                    accepted=a,
                    wasted_rows=g * (w - 1) - a,
                    acceptance=round(a / (g * (w - 1)), 6) if g else None,
                    break_even=round(threshold, 6) if threshold is not None else None,
                    us_per_token=round(t / n, 3),
                    committed_tok_s=rate,
                    vs_greedy_pct=round(100 * (rate / greedy - 1), 3) if base else None,
                )
            )
            if op == "efficiency":
                for field in ("cycle_us", "replay_us"):
                    stats[-1][field] = (
                        round(sum(r[field] * r["groups"] for r in runs) / g, 4)
                        if g and all(field in r for r in runs)
                        else None
                    )
                stats[-1]["emitted_per_group"] = round(1 + a / g, 4) if g else None
        if op == "recommend":
            stats = [max(stats, key=lambda x: x["committed_tok_s"])]
        for x in stats:
            x["committed_tok_s"] = round(x["committed_tok_s"], 4)
        rows.extend(stats)
    if not rows:
        raise ValueError("no resident groups for acceptance")
    return dict(measure="delivered decode", count=len(rows), measurements=rows)


def record(db, raw):
    item = normalize(raw)
    with db.lock():
        for r in db.records("experiments"):
            if r["run"] == item["run"] or (r["fingerprint"], r["trial"]) == (
                item["fingerprint"],
                item["trial"],
            ):
                raise ValueError("duplicate experiment trial")
        db.append("experiments", item)
    return dict(run=item["run"], fingerprint=item["fingerprint"], reason=item["reason"])


def history(
    db,
    op,
    *,
    query="",
    kernel=None,
    build=None,
    metric="committed_tok_s",
    limit=8,
    allow=(),
):
    if limit < 1 or metric not in ("committed_tok_s", "elapsed_us"):
        raise ValueError("invalid limit or metric")
    with db.lock():
        runs = list(db.records("experiments"))
    if op == "compare":
        a, b = [next((r for r in runs if r["run"] == i), None) for i in query]
        if not a or not b:
            raise ValueError("unknown run")
        changed = {k for k in IDENTITY if a[k] != b[k]}
        if (
            changed - set(allow)
            or set(allow) - {"build", "kernel", "width", "config"}
            or a["reason"]
            or b["reason"]
            or a["reference"] != b["reference"]
            or a["tokens"] != b["tokens"]
        ):
            raise ValueError("unsafe comparison")
        return dict(
            baseline=a["run"],
            candidate=b["run"],
            changed=",".join(sorted(changed)),
            tok_s_change_pct=round(
                100 * (b["committed_tok_s"] / a["committed_tok_s"] - 1), 4
            ),
        )
    if op not in ("search", "similar", "rejected", "best"):
        raise ValueError("unknown history operation")
    if op == "similar" and not build:
        raise ValueError("provide build")
    rows = [
        r
        for r in runs
        if (not kernel or kernel == r["kernel"])
        and (not build or build == r["build"])
        and (op != "rejected" or r["reason"])
        and query.casefold()
        in " ".join(str(r[k]) for k in (*IDENTITY, "run", "reason")).casefold()
    ]
    rows.reverse()
    if op == "best":
        best = {}
        for r in rows:
            if r["reason"]:
                continue
            key = fingerprint(r, (*CONTEXT, "fixture", "reference", "tokens"))
            if key not in best or (
                r[metric] > best[key][metric]
                if metric == "committed_tok_s"
                else r[metric] < best[key][metric]
            ):
                best[key] = r
        rows = list(best.values())
    return dict(
        count=len(rows),
        experiments=[
            {
                k: r[k]
                for k in (
                    "run",
                    "workload",
                    "fixture",
                    "kernel",
                    "width",
                    "build",
                    "elapsed_us",
                    "committed_tok_s",
                    "reason",
                    "fingerprint",
                )
            }
            for r in rows[:limit]
        ],
    )
