"""Calibrate on held-out baseline runs and test independent profile pairs."""
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
from math import comb, isfinite
from pathlib import Path
from statistics import median

from .blackhole import _identity, _scan


@dataclass
class Profile:
    digest: str
    selection: tuple
    values: dict


def profile_sample(lines, *, device=None, risc=None, zone=None, per_core=False, core=None):
    """Reduce a raw capture once, preserving its identity for reuse checks."""
    digest = hashlib.sha256()

    def checked():
        for line in lines:
            digest.update(line.encode("utf-8"))
            yield line

    info, stats = _scan(checked(), device, risc, zone, 1, per_core or core is not None, core)
    if info["unmatched_starts"] or info["unmatched_ends"] or not stats:
        raise ValueError("expected a nonempty profile selection with complete zone boundaries")
    values = {k: (n, Fraction(cycles, n * info["mhz"])) for k, (n, cycles, _) in stats.items()}
    return Profile(digest.hexdigest(), (device, risc, zone, per_core, core), values)


def _calibration(controls, min_us, min_percent, min_calls, limit):
    if len(controls) < 3:
        raise ValueError("supply at least three independent baseline controls")
    if type(limit) is not int or limit < 1 or type(min_calls) is not int or min_calls < 1:
        raise ValueError("limit and min_calls must be positive integers")
    if not all(type(x) in (int, float) and isfinite(x) and x >= 0 for x in (min_us, min_percent)):
        raise ValueError("threshold floors must be finite and nonnegative")
    if len({p.digest for p in controls}) != len(controls):
        raise ValueError("duplicate control capture")
    if any(p.selection != controls[0].selection for p in controls):
        raise ValueError("use the same filters for all captures")
    absolute, relative = Fraction(str(min_us)), Fraction(str(min_percent)) / 100
    keys = set().union(*(p.values for p in controls))
    thresholds = {}
    for key in keys:
        if any(key not in p.values or p.values[key][0] < min_calls for p in controls):
            continue
        times = [p.values[key][1] for p in controls]
        center = median(times)
        if center <= 0:
            continue
        spread = max(times) - min(times)
        thresholds[key] = (center, spread, max(spread, absolute, relative * center))
    if not thresholds:
        raise ValueError("no common control groups with sufficient calls and positive median")
    return thresholds, len(keys) - len(thresholds)


def calibrate(controls, *, min_us=0.1, min_percent=0.5, min_calls=1, limit=8):
    """Establish a per-group noise floor from baseline mean times."""
    thresholds, excluded = _calibration(controls, min_us, min_percent, min_calls, limit)
    rows = []
    for key in sorted(thresholds, key=lambda k: (-thresholds[k][2], k))[:limit]:
        center, spread, floor = thresholds[key]
        rows.append(dict(**_identity(key), median_us=round(float(center), 6),
                         range_us=round(float(spread), 6), threshold_us=round(float(floor), 6)))
    return dict(controls=len(controls), calibrated=len(thresholds), excluded=excluded, thresholds=rows)


def significance(controls, pairs, *, min_us=0.1, min_percent=0.5, min_calls=1,
                 alpha=0.05, limit=8):
    """One-sided exact sign tests with Holm correction over the control family."""
    thresholds, excluded = _calibration(controls, min_us, min_percent, min_calls, limit)
    if type(alpha) not in (float, int) or not 0 < alpha < 1:
        raise ValueError("alpha must be between zero and one")
    if not pairs or any(len(pair) != 2 for pair in pairs):
        raise ValueError("expected independent baseline/candidate pairs")
    seen = {p.digest for p in controls}
    for pair in pairs:
        for p in pair:
            if p.digest in seen:
                raise ValueError("reused capture across controls or pairs")
            if p.selection != controls[0].selection:
                raise ValueError("use the same filters for all captures")
            seen.add(p.digest)
    n = len(pairs)
    family = len(thresholds)
    cutoff = Fraction(str(alpha))
    needed = 1
    while family > cutoff * (1 << needed):
        needed += 1
    scores = []
    tails = {}
    for key, (_, _, threshold) in thresholds.items():
        if any(key not in p.values or p.values[key][0] < min_calls for pair in pairs for p in pair):
            continue
        deltas = [b.values[key][1] - a.values[key][1] for a, b in pairs]
        wins = sum(d > threshold for d in deltas)
        if wins not in tails:
            tails[wins] = Fraction(sum(comb(n, i) for i in range(wins, n + 1)), 1 << n)
        scores.append((tails[wins], -median(deltas), key, wins, threshold))
    if not scores:
        raise ValueError("no calibrated groups complete across every pair")
    adjusted = Fraction(0)
    rows = []
    significant = 0
    for rank, (p, neg_delta, key, wins, threshold) in enumerate(sorted(scores)):
        adjusted = min(Fraction(1), max(adjusted, p * (family - rank)))
        hit = adjusted <= cutoff
        significant += hit
        if rank < limit:
            rows.append(dict(**_identity(key), threshold_us=round(float(threshold), 6),
                             median_delta_us=round(float(-neg_delta), 6), above=wins,
                             p=float(p), p_holm=float(adjusted), significant=hit))
    status = "regression" if significant else ("insufficient_pairs" if n < needed else "not_detected")
    return dict(status=status, controls=len(controls), pairs=n, min_pairs=needed,
                alpha=alpha, calibrated=family, excluded=excluded, tested=len(scores),
                incomplete=family-len(scores), significant=significant, tests=rows)


def profile_plan(path, *, test, **options):
    path = Path(path)
    plan = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(plan, dict) or not isinstance(plan.get("controls"), list):
        raise ValueError("expected a JSON object with a controls array")
    if set(plan) - {"controls", "pairs"}:
        raise ValueError("unknown plan field, use controls and pairs only")
    selection = {k: options.pop(k) for k in ("device", "risc", "zone", "core", "per_core") if k in options}

    def read(name):
        if not isinstance(name, str) or not name:
            raise ValueError("expected a profile filename")
        with (path.parent / name).open(encoding="utf-8-sig", newline=None) as stream:
            return profile_sample(stream, **selection)

    controls = [read(name) for name in plan["controls"]]
    if not test:
        return calibrate(controls, **options)
    pairs = plan.get("pairs")
    if not isinstance(pairs, list) or any(not isinstance(pair, list) or len(pair) != 2 for pair in pairs):
        raise ValueError("expected pairs of baseline and candidate filenames")
    return significance(controls, [(read(a), read(b)) for a, b in pairs], **options)
