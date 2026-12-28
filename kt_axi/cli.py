"""Agent-friendly interface. Summarize and compare local kernel benchmarks."""

import argparse
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

from . import trace, analysis_cli
from .profile_cache import CachedProfile
from .inference import profile_plan
from .ledger import Ledger
from .logs import digest
from .ttmetal import METRICS
from .api import compare_profiles, hotspots, regressions, ops, results, stages, zones
from .output import SHARED_MIN_ROWS, compact, load_counter, render, select_output, summary


TABLES = (*analysis_cli.COMMANDS, "trace", "results", "tt-ops", "tt-stages", "tt-zones", "tt-hotspots", "tt-compare", "tt-regress", "tt-calibrate", "tt-significance")


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message):
        raise ValueError(message + " " + self.format_usage().strip())


def parser():
    cli = Parser(prog="kt", description=__doc__)
    output = cli.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="emit structured JSON instead of TOON")
    output.add_argument("--format", choices=("toon", "auto", "tsv", "space", "shared"), default=None,
                        help=f"table output (default: shared for {SHARED_MIN_ROWS}+ displayed rows, TOON otherwise)")
    cli.add_argument("--tokenizer", type=Path, help="select the smallest table using a local tokenizer.json")
    cli.add_argument("--home", default=os.getenv("KT_AXI_HOME", ".kt-axi"), help="local ledger and queue directory")
    commands = cli.add_subparsers(dest="action")
    trace.register(commands)
    analysis_cli.register(commands)
    log = commands.add_parser("log", help="summarize a log or standard input")
    log.add_argument("path", type=Path)
    log.add_argument("--grep")
    log.add_argument("--limit", type=int, default=12)
    load = commands.add_parser("ingest", help="record a runner log")
    load.add_argument("name")
    load.add_argument("path", type=Path)
    lab = commands.add_parser("tt-lab", help="ingest one checked tt-lab combined run log")
    lab.add_argument("name")
    lab.add_argument("path", type=Path)
    lab.add_argument("--fixture", required=True, help="ID of the fixed workload")
    lab.add_argument("--stage", default="total")
    stages = commands.add_parser("tt-stages", help="inspect all stages of a checked tt-lab log")
    stages.add_argument("path", type=Path)
    for name, help_text in (("tt-zones", "rank raw Blackhole profile_log_device.csv zones"),
                            ("tt-hotspots", "rank per-core zone timings against peer medians"),
                            ("tt-compare", "compare two raw profiles, baseline first"),
                            ("tt-regress", "flag slowdowns in a candidate profile, baseline first")):
        profile = commands.add_parser(name, help=help_text)
        profile.add_argument("path", type=Path)
        profile.add_argument("--cache", action="store_true", help="reuse local per-core aggregates")
        profile.add_argument("--device")
        profile.add_argument("--risc", help="exact processor name, e.g. BRISC")
        profile.add_argument("--zone", help="zone name prefix")
        profile.add_argument("--limit", type=int, default=8)
        if name != "tt-zones":
            profile.add_argument("--metric", choices=("mean", "max", "total"), default="mean")
        if name == "tt-regress":
            profile.add_argument("--min-percent", type=float, default=5, help="minimum slowdown in percent (5)")
            profile.add_argument("--min-us", type=float, default=0.1, help="minimum added microseconds (0.1)")
            profile.add_argument("--min-calls", type=int, default=1, help="minimum calls in each profile (1)")
        if name in ("tt-compare", "tt-regress"):
            profile.add_argument("candidate", type=Path)
            profile.add_argument("--per-core", action="store_true", help="also match X,Y coordinates")
            profile.add_argument("--core", help="select one X,Y coordinate on matching devices")
    for name, description in (("tt-calibrate", "learn zone thresholds from baseline controls"),
                              ("tt-significance", "test paired runs with Holm-adjusted sign tests")):
        check = commands.add_parser(name, help=description)
        check.add_argument("plan", type=Path, help="JSON paths relative to the plan file")
        check.add_argument("--device")
        check.add_argument("--risc")
        check.add_argument("--zone", help="zone name prefix")
        check.add_argument("--core", help="X,Y coordinate")
        check.add_argument("--per-core", action="store_true")
        check.add_argument("--min-us", type=float, default=0.1)
        check.add_argument("--min-percent", type=float, default=0.5)
        check.add_argument("--min-calls", type=int, default=1)
        check.add_argument("--limit", type=int, default=8)
        if name == "tt-significance":
            check.add_argument("--alpha", type=float, default=0.05)
    ops = commands.add_parser("tt-ops", help="rank TT-Metal ops_perf_results CSV timings by device")
    ops.add_argument("path", type=Path)
    ops.add_argument("--device")
    ops.add_argument("--op", help="operation prefix")
    ops.add_argument("--metric", choices=tuple(METRICS), default="kernel")
    ops.add_argument("--limit", type=int, default=8)
    run = commands.add_parser("run", help="serialize a foreground benchmark using the shared ledger lock")
    run.add_argument("--timeout", type=int, default=600)
    run.add_argument("name")
    run.add_argument("command", nargs=argparse.REMAINDER)
    results = commands.add_parser("results", help="show recent measurements")
    results.add_argument("--run")
    results.add_argument("--part", help="stage name prefix")
    results.add_argument("--cursor", help="start, tail or a returned cursor for forward pagination")
    results.add_argument("--after", help="only runs appended after this run ID")
    query = results.add_mutually_exclusive_group()
    query.add_argument("--count", action="store_true", help="count all matching rows")
    query.add_argument("--group-by", choices=("part", "run", "failed", "eq"))
    query.add_argument("--fields", help="comma-separated measurement fields")
    results.add_argument("--failed", action="store_true")
    results.add_argument("--limit", type=int, default=8)
    ab = commands.add_parser("ab", help="evaluate disjoint pairs in a predeclared JSON plan")
    ab.add_argument("plan", type=Path)
    test = commands.add_parser("experiment", help="run trusted A and B commands in alternating pairs")
    test.add_argument("name")
    test.add_argument("--a", required=True, help="JSON argument array for baseline")
    test.add_argument("--b", required=True, help="JSON argument array for candidate")
    test.add_argument("--part", required=True)
    test.add_argument("--metric", choices=["us", "cycles"], default="us")
    test.add_argument("--pairs", type=int, default=5)
    test.add_argument("--min-percent", required=True, type=float)
    test.add_argument("--timeout", type=int, default=600)
    return cli


def execute(args):
    if args.action in analysis_cli.COMMANDS:
        return analysis_cli.execute(args)
    def cached(stream):
        return CachedProfile(stream, Path(args.home).expanduser() / "profiles") if getattr(args, "cache", False) else stream
    if args.action == "trace":
        return trace.execute(args)
    if args.action == "log":
        if str(args.path) == "-":
            return digest(sys.stdin, args.grep, args.limit)
        with args.path.open(errors="replace") as stream:
            return digest(stream, args.grep, args.limit)
    if args.action in ("tt-calibrate", "tt-significance"):
        test = args.action == "tt-significance"
        return profile_plan(args.plan, test=test, device=args.device, risc=args.risc,
                            zone=args.zone, core=args.core, per_core=args.per_core,
                            min_us=args.min_us, min_percent=args.min_percent,
                            min_calls=args.min_calls, limit=args.limit,
                            **({"alpha": args.alpha} if test else {}))
    if args.action in TABLES and args.action != "results":
        with args.path.open(encoding="utf-8-sig", newline="") as stream:
            stream = cached(stream)
            if args.action in ("tt-hotspots", "tt-compare", "tt-regress"):
                options = dict(device=args.device, risc=args.risc, zone=args.zone,
                               metric=args.metric, limit=args.limit)
                if args.action == "tt-hotspots":
                    return hotspots(stream, **options)
                with args.candidate.open(encoding="utf-8-sig", newline="") as candidate:
                    candidate = cached(candidate)
                    if args.action == "tt-regress":
                        return regressions(stream, candidate, core=args.core, per_core=args.per_core,
                                           min_percent=args.min_percent, min_us=args.min_us,
                                           min_calls=args.min_calls, **options)
                    return compare_profiles(stream, candidate, core=args.core, per_core=args.per_core, **options)
            if args.action == "tt-zones":
                return zones(stream, device=args.device, risc=args.risc, zone=args.zone, limit=args.limit)
            if args.action == "tt-stages":
                return stages(stream)
            return ops(stream, metric=args.metric, device=args.device, op=args.op, limit=args.limit)
    db = Ledger(args.home)
    with db.lock():
        if args.action == "experiment":
            return db.experiment(args.name, json.loads(args.a), json.loads(args.b), args.part,
                                 args.metric, args.min_percent, args.pairs, args.timeout)
        if args.action == "run":
            return db.run(args.name, args.command, args.timeout)
        if args.action == "tt-lab":
            return db.ingest(args.name, args.path, profile=dict(fixture=args.fixture, stage=args.stage))
        if args.action == "ingest":
            return db.ingest(args.name, args.path)
        if args.action == "results":
            fields = args.fields.split(",") if args.fields is not None else None
            if fields is None and not (args.json or args.count or args.group_by):
                fields = ["run", "part", "us", "cycles", "eq", "failed"]
            return results(db, run=args.run, part=args.part, failed=args.failed, limit=args.limit, fields=fields,
                           after=args.after, count_only=args.count, group_by=args.group_by, cursor=args.cursor)
        plan = json.loads(args.plan.read_text())
        if not isinstance(plan, dict) or plan.get("metric") not in ("us", "cycles"):
            raise ValueError("plan metric must be us or cycles")
        return db.compare(plan["pairs"], plan["part"], plan["metric"], plan["min_percent"])


def main():
    as_json = "--json" in sys.argv[1:sys.argv.index("--") if "--" in sys.argv else None]
    try:
        cli = parser()
        args = cli.parse_args()
        as_json = args.json
        if args.tokenizer and (args.action not in TABLES or as_json or args.format not in (None, "auto")):
            raise ValueError("--tokenizer requires a table command with automatic output")
        if args.action is None:
            result = dict(bin=str(Path(sys.argv[0]).resolve()).replace(str(Path.home()), "~"),
                          description=__doc__, help="kt --help")
        else:
            result = execute(args)
        code = int(bool(result["flagged"])) if args.action == "tt-regress" else int(bool(result.get("failed", False)))
        if args.action == "tt-significance":
            code = {"regression": 1, "insufficient_pairs": 3, "not_detected": 0}[result["status"]]
        if as_json:
            text = json.dumps(result, separators=(",", ":"), allow_nan=False)
        elif args.tokenizer:
            _, text, _ = select_output(result, load_counter(args.tokenizer))
        elif args.action in TABLES:
            text = compact(result, args.format)
        elif args.action == "log":
            text = compact(summary(result), args.format)
        else:
            text = render(summary(result))
    except (sqlite3.Error, ValueError, OSError, KeyError, TypeError, OverflowError, re.error) as exc:
        error = dict(error=str(exc), help="kt --help")
        text = json.dumps(error, separators=(",", ":")) if as_json else render(error)
        code = 2
    print(text)
    return code
