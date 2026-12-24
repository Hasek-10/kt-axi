"""Read KT runner lines and summarize large logs in one pass."""

import math
import re
import shlex
from collections import deque


def parse_line(line):
    if not line.startswith("KT "):
        return None
    row = {}
    payload = line[3:].rstrip()
    # Some timing runners append a parenthesized explanation after mode.
    annotation = re.search(r"(?<= )mode=[a-zA-Z0-9_]+ (\(.*\))$", payload)
    if annotation:
        row["note"] = annotation[1]
        payload = payload[:annotation.start(1)]
    for token in shlex.split(payload):
        key, sep, value = token.partition("=")
        if not sep or not key.isidentifier() or key in row:
            raise ValueError(f"malformed or duplicate KT field {key!r}")
        if key in ("rows", "ctx", "rc", "samples"):
            value = int(value)
        if key == "eq":
            if value not in ("yes", "no", "true", "false"):
                raise ValueError("expected eq=yes or eq=no")
            value = value in ("yes", "true")
        if key in ("us", "median_us", "cycles"):
            value = float(value)
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"invalid {key}")
        row[key] = value
    if not row.get("part"):
        raise ValueError("KT line missing part")
    return row


FAIL = re.compile(r"\b(?:FAIL|FAILED|WATCHDOG|TT_FATAL|FIRST DIVERGENCE|NOT FINITE)\b")
INTEREST = re.compile(r"^KT |\bPASS\b|BIT-EQUAL|Traceback|\w+(?:Error|Exception):|\d+ passed")


def digest(lines, pattern=None, limit=12):
    """Retain first failures even when later result lines fill the tail."""
    if limit < 1:
        raise ValueError("limit must be positive")
    match = re.compile(pattern) if pattern else INTEREST
    total = count = errors = 0
    first = []
    tail = deque(maxlen=limit)
    for total, line in enumerate(lines, 1):
        failure = FAIL.search(line)
        if failure:
            errors += 1
        if match.search(line) or (failure and not pattern):
            count += 1
            item = [total, line.rstrip()[:300]]
            if failure and not pattern and len(first) < min(limit, 4):
                first.append(item)
            else:
                tail.append(item)
    remaining = limit - len(first)
    return dict(lines=total, failures=errors, matches=count,
                selected=sorted(first + (list(tail)[-remaining:] if remaining else [])))
