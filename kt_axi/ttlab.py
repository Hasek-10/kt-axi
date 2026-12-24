"""Convert one tt-lab --check --profile combined log to a KT measurement."""

import hashlib
import re

from .logs import FAIL


def _checked(lines):
    tokens = []
    counts = []
    costs = {}
    for line in lines:
        if FAIL.search(line):
            raise ValueError("failed tt-lab run")
        if m := re.search(r"logits exact match: (\d+) tokens", line):
            counts.append(int(m[1]))
        if m := re.search(r"next token (-?\d+)", line):
            tokens.append(int(m[1]))
        if m := re.match(r"^  (\S.*?)\s+(\d+) cycles/token", line):
            costs.setdefault(m[1].strip(), []).append(int(m[2]))
    if not costs or len(counts) != 1 or counts[0] <= 0 or not tokens:
        raise ValueError("expected one checked tt-lab run with token IDs and one positive stage timing")
    return tokens, counts[0], costs


def stages(lines):
    """List timings from a single checked tt-lab profile without ingesting it."""
    _, samples, costs = _checked(lines)
    if any(len(values) != 1 for values in costs.values()):
        raise ValueError("duplicate tt-lab stage")
    return dict(samples=samples, stages=[dict(part=k, cycles=v[0]) for k, v in costs.items()])


def profile(lines, fixture, stage="total"):
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", fixture):
        raise ValueError("use a fixture ID or digest")
    tokens, samples, timings = _checked(lines)
    costs = timings.get(stage, [])
    if len(costs) != 1 or costs[0] <= 0:
        raise ValueError("expected one positive stage timing")
    stream = ",".join(map(str, tokens)).encode()
    return dict(part=stage, cycles=costs[0], eq=True, fixture=fixture,
                output=hashlib.sha256(stream).hexdigest(), samples=samples)
