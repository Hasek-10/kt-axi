"""Check joint replay using archived runner summaries and independent correctness hashes."""
import json
import statistics
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
from kt_axi.api import optimize, check_direction


def read(path, arm):
    fixtures = defaultdict(dict)
    for line in path.read_text().splitlines():
        if line.startswith("PARITY "):
            _, fixture, key, digest = line.split()
            if key in ("G", arm):
                fixtures[fixture][key] = digest
        if line.startswith("PROOFS "):
            fields = line.split()
            if len(fields) == 3 or fields[2] == arm:
                fixtures[fields[1]]["proof"] = fields[-1]
        if not line.startswith(("KT part=adaptive ", "KT part=stage ")):
            continue
        d = dict(z.split("=", 1) for z in line.split()[1:])
        if d["arm"] != arm:
            continue
        if d["eq"] != "yes":
            raise ValueError("parity failure")
        row = fixtures[d["fixture"]]
        if "phase" in d:
            row[d["phase"]] = float(d["us"])
        else:
            row.update(
                {
                    k: float(d[k])
                    for k in ("groups", "emitted", "visible", "cycle_us", "ctx")
                }
            )
    if not fixtures:
        raise ValueError("missing fixtures")
    for row in fixtures.values():
        if row["G"] != row[arm] or row["groups"] <= 0:
            raise ValueError("invalid output or counts")
        # Wall encloses the replay. The two must never be summed.
        row["host"] = row["wall"] - row["replay"]
        row["outer"] = row["cycle_us"] - row["wall"]
        if min(row[k] for k in ("host", "outer", "replay")) <= 0:
            raise ValueError("bad interval")
    return fixtures


def pairs(a, b):
    if a.keys() != b.keys():
        raise ValueError("unmatched inputs")
    for f, x in a.items():
        if any(
            x[k] != b[f][k]
            for k in ("G", "proof", "ctx", "groups", "emitted", "visible")
        ):
            raise ValueError("unmatched outputs or drafts")
    return a, b


def evaluate(train, test, leave_out, baseline):
    a, b = train
    x, y = test
    stages = (
        ["draft", "host", "replay", "commit"]
        if baseline == "commit"
        else ["host", "replay"]
    )
    results = []
    consistent = 0
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "trace"
        for name, r in x.items():
            other = [k for k in a if k != name or not leave_out]

            def median(field, records):
                return statistics.median(records[k][field] for k in other)

            # Normalize host preparation to a typical candidate. Preserve the
            # held-out replay duration with the measured median paired delta.
            changes = []
            for stage in stages:
                duration = median(stage, b)
                if stage == "replay":
                    duration = r[stage] + statistics.median(
                        b[k][stage] - a[k][stage] for k in other
                    )
                changes.append(dict(stage=stage, duration_us=duration))
            start = r["cycle_us"] - sum(r[k] for k in stages)
            if start < 0:
                raise ValueError("overlapping summaries")
            spans = []
            for stage in stages:
                spans.append(
                    dict(
                        chip="host",
                        core="driver",
                        kind="work",
                        layer=-1,
                        stage=stage,
                        id=stage,
                        start=start,
                        end=start + r[stage],
                    )
                )
                start += r[stage]
            path.write_text(
                json.dumps(dict(fixture=name, group=0, rows=3, spans=spans))
            )
            model = optimize(path, "scenario", changes=changes)
            control = optimize(
                path, "scenario", changes=[c for c in changes if c["stage"] == baseline]
            )
            check = check_direction(
                model["saved_us"], [a[k]["cycle_us"] - b[k]["cycle_us"] for k in other]
            )
            consistent += int(check["direction_check"] == "consistent_direction")
            results.append(
                (
                    r["groups"],
                    r["cycle_us"] - y[name]["cycle_us"],
                    model["saved_us"],
                    control["saved_us"],
                )
            )
    n = sum(v[0] for v in results)

    def mean(fun):
        return round(sum(v[0] * fun(*v[1:]) for v in results) / n, 3)

    return dict(
        consistent_directions=consistent,
        fixtures=len(results),
        groups=int(n),
        observed_us=mean(lambda o, p, c: o),
        modeled_us=mean(lambda o, p, c: p),
        mae_us=mean(lambda o, p, c: abs(o - p)),
        single_stage_mae_us=mean(lambda o, p, c: abs(o - c)),
        zero_change_mae_us=mean(lambda o, p, c: abs(o)),
        direction_hits=sum(o * p > 0 for _, o, p, _ in results),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    d = p.parse_args().directory

    def load(run, arm):
        return read(d / f"verify{run}.txt", arm)

    commit = pairs(load("272a", "D"), load("272b", "D"))
    print(
        json.dumps(dict(case="272-loo", **evaluate(commit, commit, True, "commit"))),
        flush=True,
    )
    for candidate in ("N", "Y"):
        train = pairs(load("273a", "B"), load("273a", candidate))
        test = pairs(load("273c", "B"), load("273c", candidate))
        pairs(train[0], test[0])
        print(
            json.dumps(
                dict(
                    case="273a-to-c-" + candidate, **evaluate(train, test, True, "host")
                )
            ),
            flush=True,
        )
