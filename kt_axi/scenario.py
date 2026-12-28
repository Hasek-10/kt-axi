"""Multi-stage replay using measured dependency and lane constraints."""
from .trace import number, durations


def scenario(groups, rules, limit):
    if not isinstance(rules, list) or not rules:
        raise ValueError("supply a nonempty list of changes")
    for rule in rules:
        if not isinstance(rule, dict) or rule.keys() - {
            "stage",
            "chip",
            "core",
            "layer",
            "duration_us",
            "cut_pct",
            "gap_us",
        }:
            raise ValueError("unknown scenario field")
        if not isinstance(rule.get("stage"), str) or not rule["stage"]:
            raise ValueError("stage required")
        if "layer" in rule and (
            not isinstance(rule["layer"], int) or isinstance(rule["layer"], bool)
        ):
            raise ValueError("invalid layer")
        if "duration_us" in rule and "cut_pct" in rule:
            raise ValueError("choose duration or reduction")
        if not {"duration_us", "cut_pct", "gap_us"} & rule.keys():
            raise ValueError("missing change")
        for field in ("gap_us", "duration_us"):
            if field in rule and not number(rule[field]):
                raise ValueError("invalid time")
        cut = rule.get("cut_pct", 0)
        if type(cut) not in (int, float) or not number(abs(cut)) or cut > 100:
            raise ValueError("invalid reduction")
    hits = [0] * len(rules)
    rows = []
    for (name, index), (g, order) in groups.items():
        ends = {}
        measured = {}
        changed = 0
        for s, deps, gap in order:
            keys = [
                i
                for i, r in enumerate(rules)
                if all(
                    s[k] == r[k] for k in ("stage", "chip", "core", "layer") if k in r
                )
            ]
            if len(keys) > 1:
                raise ValueError("overlapping changes on one span")
            rule = {}
            if keys:
                hits[keys[0]] += 1
                changed += 1
                rule = rules[keys[0]]
            # Separate the wait's release constraint from its residual service time.
            start = max((ends[k] for k in deps), default=0) + rule.get("gap_us", gap)
            exposed = s["start"]
            for k in s.get("until", []):
                start = max(start, ends[k])
                exposed = max(exposed, measured[k])
            service = rule.get(
                "duration_us", (s["end"] - exposed) * (1 - rule.get("cut_pct", 0) / 100)
            )
            end = start + service
            if not number(end):
                raise ValueError("invalid modeled duration")
            ends[s["id"]] = end
            measured[s["id"]] = s["end"]
        before = durations(order)
        after = max(ends.values())
        rows.append(
            dict(
                fixture=name,
                group=index,
                changed=changed,
                measured_us=before,
                modeled_us=after,
                saved_us=before - after,
            )
        )
    if not all(hits):
        raise ValueError("unmatched scenario change")
    before = sum(x["measured_us"] for x in rows)
    after = sum(x["modeled_us"] for x in rows)
    for row in rows:
        for field in ("measured_us", "modeled_us", "saved_us"):
            row[field] = round(row[field], 6)
    return dict(
        model="joint dependency replay",
        changed_spans=sum(hits),
        measured_us=round(before, 6),
        modeled_us=round(after, 6),
        saved_us=round(before - after, 6),
        saved_pct=round(100 * (before - after) / before, 5),
        analysis=rows[:limit],
    )


def check_direction(predicted_us, paired_savings_us):
    """Conservative sign check on separate calibration observations in the same units."""
    samples = list(paired_savings_us)
    if len(samples) < 2 or not all(
        type(v) in (int, float) and number(abs(v)) for v in [predicted_us, *samples]
    ):
        raise ValueError("need finite forecast and at least two paired savings")
    lo, hi = min(samples), max(samples)
    if lo <= 0 <= hi:
        status = "mixed_or_zero"
    elif predicted_us * lo <= 0:
        status = "contradicted"
    else:
        status = "consistent_direction"
    return dict(
        direction_check=status,
        calibration_pairs=len(samples),
        min_saving_us=lo,
        max_saving_us=hi,
    )


def _joint_rank(n, horizon, coverage):
    """Smallest calibration order statistic covering all future absolute errors."""
    from fractions import Fraction
    from math import comb

    # In a uniformly ordered pool of n calibration and m future scores, all
    # future scores precede the kth calibration score iff their m positions
    # are in the first k + m - 1 slots. Ties can only improve closed coverage.
    target = Fraction(str(coverage))
    if n * target.denominator < (n + horizon) * target.numerator:
        return n + 1
    threshold = comb(n + horizon, horizon) * target.numerator
    lo, hi = 1, n
    while lo < hi:
        mid = (lo + hi) // 2
        if comb(mid + horizon - 1, horizon) * target.denominator >= threshold:
            hi = mid
        else:
            lo = mid + 1
    return lo


def forecast(predicted_us, observations, *, context, scheduler, cold, coverage=0.9, horizon=1):
    """Split-conformal interval from disjoint process pairs with measured prediction errors."""
    if (
        not isinstance(context, str)
        or not context
        or not isinstance(scheduler, str)
        or not scheduler
        or not isinstance(cold, bool)
        or type(horizon) is not int or horizon < 1
        or not 0 < coverage < 1
    ):
        raise ValueError("invalid calibration stratum")

    def finite(v):
        return type(v) in (int, float) and number(abs(v))

    if not finite(predicted_us):
        raise ValueError("invalid prediction")
    seen = set()
    errors = []
    savings = []
    excluded = 0
    for row in observations:
        state = row.get("cold")
        if "request_index" in row:
            ordinal = row["request_index"]
            if not isinstance(ordinal, int) or isinstance(ordinal, bool) or ordinal < 0:
                raise ValueError("invalid process request index")
            if "cold" not in row:
                state = ordinal == 0
        if not isinstance(state, bool):
            raise ValueError("explicit cold flag or request index required")
        if (row["context"], row["scheduler"], state) != (
            context,
            scheduler,
            cold,
        ):
            excluded += 1
            continue
        for key in ("baseline_run", "candidate_run"):
            run = row[key]
            if not isinstance(run, str) or not run or run in seen:
                raise ValueError("reused or invalid calibration run")
            seen.add(run)
        actual = row["observed_us"]
        if not finite(actual) or not finite(row["predicted_us"]):
            raise ValueError("invalid paired observation")
        errors.append(abs(row["predicted_us"] - actual))
        savings.append(actual)
    n = len(errors)
    rank = _joint_rank(n, horizon, coverage)
    out = dict(
        context=context,
        scheduler=scheduler,
        cold=cold,
        coverage=coverage,
        independent_pairs=n,
        excluded=excluded,
        decision="abstain",
        reason="insufficient calibration",
    )
    if horizon != 1:
        out["horizon"] = horizon
    if n < 2 or rank > n:
        return out
    if horizon != 1:
        out["calibration_rank"] = rank
    radius = sorted(errors)[rank - 1]
    low, high = predicted_us - radius, predicted_us + radius
    out.update(low_us=low, high_us=high)
    sign = check_direction(predicted_us, savings)["direction_check"]
    if sign != "consistent_direction":
        out["reason"] = sign
    elif low <= 0 <= high:
        out["reason"] = "interval includes zero"
    else:
        out.update(
            decision="faster" if low > 0 else "slower", reason="consistent calibration"
        )
    return out
