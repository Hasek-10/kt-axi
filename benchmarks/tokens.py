"""Response-only token study. Install kt-axi and tiktoken==0.12.0 first."""
import argparse
import csv
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile

import tiktoken

from kt_axi.ledger import Ledger

FIELDS = ["part", "rows", "us", "eq"]
AWK = r'''/^KT part=/ && index($2,"part="prefix)==1 {
    delete v
    for(i=2;i<=NF;i++) {
        if(substr($i,1,1)=="(")break
        split($i,p,"=")
        v[p[1]]=p[2]
    }
    print v["part"] "," v["rows"] "," v["us"] "," v["eq"]
}'''


def normalize(row):
    part, rows, us, eq = row
    return (part, int(rows) if rows else None, float(us) if us else None,
            {"": None, "yes": True, "no": False, "true": True, "false": False}[eq])


def synthetic(path, i):
    with path.open("w") as stream:
        for j in range(68):
            name = "verify_replay" if j == 0 else ("verify_" if j < 51 else "step_") + str(j)
            us = (i + 1) * 123.45 + j
            print(f"KT part={name} rows=4 us={us:.2f} eq=yes samples=30 median_us={us+.5:.2f}", file=stream)


def trial(path, directory):
    ledger = Ledger(directory)
    record = ledger.ingest("sample", path)
    if record["failed"]:
        raise ValueError("expected a successful KT log")
    cli = [sys.executable, "-m", "kt_axi", "--home", directory]
    for task, prefix in [("single", "verify_replay"), ("verify", "verify_"), ("all", "")]:
        def capture(*command):
            return subprocess.check_output(command, text=True)

        raw = capture("grep", "^KT part=" + prefix, path)
        projected = capture("awk", "-v", "prefix=" + prefix, AWK, path)
        flags = ["results", "--limit", "10000", "--part", prefix]
        fields = ["--fields", ",".join(FIELDS)]
        full = capture(*cli, "--json", *flags)
        compact = capture(*cli, "--json", *flags, *fields)
        formatted = json.dumps(json.loads(compact), indent=2, ensure_ascii=False) + "\n"
        responses = dict(grep=raw, awk=projected, json=full, selected_json=compact, formatted=formatted)
        toon = capture(*cli, "--format", "toon", *flags, *fields)
        default = capture(*cli, *flags, *fields)
        shared = capture(*cli, "--format", "shared", *flags, *fields)
        responses.update(default=default, shared=shared)
        auto = capture(*cli, "--format", "auto", *flags, *fields)
        if auto != toon:
            total, label, keys, *body = auto.splitlines()
            if (total != f"count: {len(body)}" or label != f"results[{len(body)}]:"
                    or keys.split("\t") != FIELDS
                    or [normalize(["" if v == "null" else v for v in line.split("\t")]) for line in body]
                    != [normalize(row) for row in csv.reader(projected.splitlines())]):
                raise ValueError("adaptive result mismatch")
        responses["auto"] = auto
        expected = [normalize(row) for row in csv.reader(projected.splitlines())]
        if not expected or len(expected) != len(raw.splitlines()):
            raise ValueError("empty or inconsistent selection")
        for response in [full, compact, formatted]:
            doc = json.loads(response)
            if doc["count"] != len(expected) or [tuple(r.get(k) for k in FIELDS) for r in doc["results"]] != expected:
                raise ValueError("JSON result mismatch")
        if len(expected) == 1:
            single = dict(line.split(": ", 1) for line in toon.splitlines())
            if normalize(["" if single[f] == "null" else single[f] for f in FIELDS]) != expected[0]:
                raise ValueError("TOON detail mismatch")
            yield task, 1, dict(**responses, axi=toon)
            continue
        count, header, *data = toon.splitlines()
        if (count != f"count: {len(expected)}" or header != f"results[{len(expected)}]{{part,rows,us,eq}}:"
                or [normalize(["" if x == "null" else x for x in row])
                    for row in csv.reader(data, skipinitialspace=True)] != expected):
            raise ValueError("TOON result mismatch")
        yield task, len(expected), dict(**responses, axi=toon)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="*")
    args = parser.parse_args()
    enc = tiktoken.get_encoding("o200k_base")
    readings = {}
    with tempfile.TemporaryDirectory() as tmp:
        paths = args.paths or [Path(tmp) / f"{i}.out" for i in range(5)]
        for i, path in enumerate(paths):
            if not args.paths:
                synthetic(path, i)
            for task, n, responses in trial(path, Path(tmp) / str(i)):
                readings.setdefault(task, []).append(dict(rows=n, **{
                    k: len(enc.encode_ordinary(v)) for k, v in responses.items()}))
    for name, samples in readings.items():
        print(json.dumps(dict(task=name, repetitions=len(samples), mean={
            k: statistics.mean(row[k] for row in samples) for k in samples[0]}, samples=samples)))


if __name__ == "__main__":
    main()
