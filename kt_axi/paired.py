"""Paired timing analysis. One independent run pair per bootstrap unit."""

import math
import random
import statistics


def compare_pairs(pairs, min_percent, seed=0):
    """Return percentage change in cost, where negative means faster."""
    if not 0 < min_percent < 100:
        raise ValueError("minimum effect must be between 0 and 100 percent")
    changes = []
    for a, b in pairs:
        if any(type(x) not in (float, int) or not math.isfinite(x) or x <= 0 for x in (a, b)):
            raise ValueError("expected two positive finite durations per pair")
        change = (b - a) / a
        if not math.isfinite(change * 100):
            raise ValueError("invalid relative difference")
        changes.append(change)
    n = len(changes)
    if n < 5:
        raise ValueError("at least five independent pairs required")
    rng = random.Random(seed)
    means = sorted(sum(rng.choices(changes, k=n)) / n for _ in range(10_000))
    # tt-lab uses the 251st and 9750th sorted samples.
    lo, hi = means[250], means[9749]
    threshold = min_percent / 100
    if hi < -threshold:
        verdict = "B faster"
    elif lo > threshold:
        verdict = "B slower"
    elif lo >= -threshold and hi <= threshold:
        verdict = "no difference"
    else:
        verdict = "inconclusive"
    return dict(pairs=n, mean_pct=statistics.mean(changes)*100, low_pct=lo*100,
                high_pct=hi*100, min_pct=min_percent, verdict=verdict, seed=seed)
