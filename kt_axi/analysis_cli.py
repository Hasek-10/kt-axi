"""CLI bindings for offline analysis."""
import json
from pathlib import Path
import subprocess
from .experiments import decode, history, record, resident_runs
from .optimization import optimize, TAGS
from .ledger import Ledger

COMMANDS = ("decode", "optimize", "history")


def register(commands):
    d = commands.add_parser(
        "decode", help="analyze measured resident widths"
    ).add_subparsers(dest="op", required=True)
    for op in ("widths", "efficiency", "acceptance", "recommend"):
        p = d.add_parser(op)
        p.add_argument("path", type=Path, nargs="+")
        p.add_argument(
            "--by",
            choices=["position"] if op == "acceptance" else ["workload", "fixture"],
            default="position" if op == "acceptance" else "workload",
        )
        p.add_argument(
            "--resident-archive", action="store_true", help="import G/2/3/4 summaries"
        )
        p.add_argument(
            "--verified",
            action="store_true",
            help="attest upstream output parity for resident archives",
        )
        for key in ("build", "model", "config", "hardware"):
            p.add_argument("--" + key)
    o = commands.add_parser(
        "optimize", help="model opportunities from trace JSONL"
    ).add_subparsers(dest="op", required=True)
    for op in (
        "opportunities",
        "bottlenecks",
        "simulate",
        "roofline",
        "correlate",
        "imbalance",
    ):
        p = o.add_parser(op)
        p.add_argument("path", type=Path)
        p.add_argument("--fixture")
        p.add_argument("--group", type=int)
        p.add_argument("--limit", type=int, default=8)
        p.add_argument("--annotations", type=Path, action="append", default=[])
        if op == "simulate":
            p.add_argument("--stage", required=True)
            p.add_argument(
                "--faster",
                required=True,
                type=float,
                help="percent reduction in marked duration",
            )
        elif op == "roofline":
            for key in ("tflops", "dram-gbs", "link-gbs"):
                p.add_argument("--" + key, type=float, required=True)
        else:
            p.add_argument(
                "--by",
                choices={
                    "correlate": ("path", *TAGS, "stage", "layer"),
                    "imbalance": ("chip", "core"),
                }.get(op, ("stage", "layer")),
            )
    h = commands.add_parser("history", help="local experiment registry").add_subparsers(
        dest="op", required=True
    )
    h.add_parser("record").add_argument("path", type=Path)
    p = h.add_parser("compare")
    p.add_argument("query", nargs=2)
    p.add_argument(
        "--allow",
        choices=("width", "config", "kernel", "build"),
        action="append",
        default=[],
    )
    for op in ("search", "best", "similar", "rejected"):
        p = h.add_parser(op)
        if op == "search":
            p.add_argument("query")
        p.add_argument("--build", required=op == "similar")
        p.add_argument("--kernel")
        p.add_argument("--limit", type=int, default=8)
        if op == "best":
            p.add_argument(
                "--metric",
                choices=("elapsed_us", "committed_tok_s"),
                default="committed_tok_s",
            )


def execute(args):
    def options(keys):
        return {k: getattr(args, k) for k in keys.split() if hasattr(args, k)}

    if args.action == "optimize":
        return optimize(
            args.path,
            args.op,
            **options(
                "fixture group annotations limit by faster stage tflops dram_gbs link_gbs"
            ),
        )
    if args.action == "decode":

        def records():
            for path in args.path:
                with path.open() as stream:
                    if args.resident_archive:
                        yield from resident_runs(
                            json.load(stream),
                            trial=path.stem,
                            **options("build hardware model config verified"),
                        )
                    else:
                        if args.verified:
                            raise ValueError(
                                "--verified only applies to resident archives"
                            )
                        for line in stream:
                            yield json.loads(line)

        return decode(records(), args.op, by=args.by)
    db = Ledger(args.home)
    if args.op == "record":
        return record(db, json.loads(args.path.read_text()))
    if getattr(args, "build", None) == "HEAD":
        proc = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"], capture_output=True, text=True
        )
        if proc.returncode:
            raise ValueError("cannot resolve HEAD")
        args.build = proc.stdout.strip()
    return history(db, args.op, **options("query kernel build limit metric allow"))
