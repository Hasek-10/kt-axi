"""Convert one tt-lab --check --profile combined log to a KT measurement."""

import hashlib
import re

from .logs import FAIL


def profile(lines, fixture, stage="total"):
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", fixture):
        raise ValueError("use a fixture ID or digest")
    tokens = []
    counts = []
    costs = []
    for line in lines:
        if FAIL.search(line):
            raise ValueError("failed tt-lab run")
        if m := re.search(r"logits exact match: (\d+) tokens", line):
            counts.append(int(m[1]))
        if m := re.search(r"next token (-?\d+)", line):
            tokens.append(int(m[1]))
        if m := re.match(r"^  (\S.*?)\s+(\d+) cycles/token", line):
            if m[1].strip() == stage:
                costs.append(int(m[2]))
    if len(costs) != 1 or costs[0] <= 0 or len(counts) != 1 or counts[0] <= 0 or not tokens:
        raise ValueError("expected one checked tt-lab run with token IDs and one positive stage timing")
    stream = ",".join(map(str, tokens)).encode()
    return dict(part=stage, cycles=costs[0], eq=True, fixture=fixture,
                output=hashlib.sha256(stream).hexdigest(), samples=counts[0])
