"""Append-only, local run records. The runner owns the correctness oracle."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
from contextlib import contextmanager

from .logs import FAIL, parse_line
from .paired import compare_pairs


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def checked_id(name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", name):
        raise ValueError("expected an identifier of 1 to 100 alphanumeric, dot, dash or underscore characters")
    return name


class Ledger:
    def __init__(self, home):
        self.home = Path(home).expanduser()
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)

    @contextmanager
    def lock(self):
        with (self.home / "queue.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def records(self, table="runs"):
        path = self.home / (table + ".jsonl")
        if path.exists():
            with path.open() as f:
                for line in f:
                    yield json.loads(line)

    def append(self, table, record):
        with (self.home / (table + ".jsonl")).open("a") as f:
            f.write(json.dumps(record, allow_nan=False) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def check_new(self, name):
        if any(r["run"] == checked_id(name) for r in self.records()):
            raise ValueError("run already recorded")

    def ingest(self, name, path, rc=0, *, profile=None):
        checked_id(name)
        self.check_new(name)
        rows = []
        bad = rc != 0
        with Path(path).open(errors="replace") as f:
            if profile is not None:
                from .ttlab import profile as convert
                rows.append(convert(f, **profile))
            else:
                for line in f:
                    if FAIL.search(line):
                        bad = True
                    row = parse_line(line)
                    if row is not None:
                        rows.append(row)
                        if row.get("eq") is False or row.get("rc", 0):
                            bad = True
        if not rows:
            bad = True
        record = dict(run=name, timestamp=int(time.time()), sha256=sha256(path), rc=rc, failed=bad, results=rows)
        self.append("runs", record)
        return record

    def run(self, name, command, timeout):
        self.check_new(checked_id(name))
        if not command or timeout <= 0:
            raise ValueError("a foreground command and positive timeout are required")
        path = self.home / (name + ".out")
        with path.open("xb") as out:
            proc = subprocess.Popen(command, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                rc = proc.wait(timeout=timeout)
            except BaseException as exc:
                import signal
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
                if not isinstance(exc, subprocess.TimeoutExpired):
                    raise
                rc = 124
        return self.ingest(name, path, rc)

    def compare(self, pairs, part, metric, minimum):
        runs = {r["run"]: r for r in self.records()}
        used = set()
        costs = []
        expected = None
        hashes = []
        for pair in pairs:
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError("expected [control, candidate] per pair")
            values = []
            for name in pair:
                if name in used or name not in runs:
                    raise ValueError(f"reused or unknown run {name}")
                used.add(name)
                run = runs[name]
                rows = [r for r in run["results"] if r["part"] == part]
                if run["failed"] or len(rows) != 1 or rows[0].get("eq") is not True:
                    raise ValueError(f"{name} requires one matching, explicitly checked measurement")
                row = rows[0]
                signature = [row.get(k) for k in ("fixture", "output", "rows", "ctx", "samples")]
                if not all(signature[:2]) or (expected is not None and signature != expected):
                    raise ValueError(f"{name} missing or mismatched fixture, output, shape or sample count")
                expected = signature
                hashes.append(run["sha256"])
                values.append(row.get(metric))
            costs.append(values)
        result = compare_pairs(costs, minimum)
        key = sorted(sorted(pair) for pair in pairs)
        for item in self.records("comparisons"):
            if item["key"] == key and item["part"] == part and item["metric"] == metric:
                raise ValueError("already recorded in comparisons.jsonl")
        self.append("comparisons", dict(key=key, runs=pairs, part=part, metric=metric,
                                        costs=costs, hashes=hashes, signature=expected, **result))
        return result

    def experiment(self, name, a, b, part, metric, minimum, count=5, timeout=600):
        """Execute two trusted argument vectors in alternating order under the caller's lock."""
        checked_id(name)
        if count < 5 or timeout <= 0 or not part or metric not in ("us", "cycles"):
            raise ValueError("expected at least five pairs, positive timeout, a part and us or cycles")
        if not 0 < minimum < 100:
            raise ValueError("minimum effect must be between 0 and 100 percent")
        for command in (a, b):
            if not isinstance(command, list) or not command or not all(isinstance(t, str) for t in command):
                raise ValueError("commands must be nonempty JSON arrays of strings")
        pairs = [[f"{name}-{arm}{i}" for arm in "ab"] for i in range(count + 1)]
        for pair in pairs:
            for tag in pair:
                self.check_new(checked_id(tag))
                if (self.home / (tag + ".out")).exists():
                    raise ValueError(f"output exists for {tag}")
        plan = dict(warmup=pairs[0], pairs=pairs[1:], part=part, metric=metric, min_percent=minimum,
                    order="warmup AB, then alternating AB BA", timeout=timeout,
                    argv_sha256=[hashlib.sha256(json.dumps(c).encode()).hexdigest() for c in (a, b)])
        with (self.home / (name + ".plan.json")).open("x") as stream:
            json.dump(plan, stream)
        for i, pair in enumerate(pairs):
            for j in ((1, 0) if i and i % 2 == 0 else (0, 1)):
                record = self.run(pair[j], (a, b)[j], timeout)
                if record["failed"]:
                    return record
                rows = [r for r in record["results"] if r["part"] == part]
                if (len(rows) != 1 or rows[0].get("eq") is not True or not rows[0].get(metric)
                        or not rows[0].get("fixture") or not rows[0].get("output")):
                    raise ValueError(f"missing checked {part} measurement for {pair[j]}")
        return self.compare(pairs[1:], part, metric, minimum)
