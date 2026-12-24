"""Agent-friendly interface. Summarize and compare local kernel benchmarks."""

import argparse
import json
import os
from pathlib import Path
import re
import sys

from .ledger import Ledger
from .logs import digest


from .api import results
from .output import render, summary


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message):
        raise ValueError(message + " " + self.format_usage().strip())


def parser():
    cli = Parser(prog="kt", description=__doc__)
    cli.add_argument("--json", action="store_true", help="emit structured JSON instead of TOON")
    cli.add_argument("--home", default=os.getenv("KT_AXI_HOME", ".kt-axi"), help="local ledger and queue directory")
    commands = cli.add_subparsers(dest="action")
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
    run = commands.add_parser("run", help="serialize a foreground benchmark using the shared ledger lock")
    run.add_argument("--timeout", type=int, default=600)
    run.add_argument("name")
    run.add_argument("command", nargs=argparse.REMAINDER)
    results = commands.add_parser("results", help="show recent measurements")
    results.add_argument("--run")
    results.add_argument("--part", help="stage name prefix")
    results.add_argument("--fields", help="comma-separated measurement fields")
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
    if args.action == "log":
        if str(args.path) == "-":
            return digest(sys.stdin, args.grep, args.limit)
        with args.path.open(errors="replace") as stream:
            return digest(stream, args.grep, args.limit)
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
            if fields is None and not args.json:
                fields = ["run", "part", "us", "cycles", "eq", "failed"]
            return results(db, run=args.run, part=args.part, failed=args.failed, limit=args.limit, fields=fields)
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
        if args.action is None:
            result = dict(bin=str(Path(sys.argv[0]).resolve()).replace(str(Path.home()), "~"),
                          description=__doc__, help="kt --help")
        else:
            result = execute(args)
        code = int(result.get("failed", False))
    except (ValueError, OSError, KeyError, TypeError, OverflowError, re.error) as exc:
        result = dict(error=str(exc), help="kt --help")
        code = 2
    print(json.dumps(result, separators=(",", ":"), allow_nan=False) if as_json else render(summary(result)))
    return code
