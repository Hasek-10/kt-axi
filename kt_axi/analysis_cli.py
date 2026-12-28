"""CLI bindings for offline analysis."""
import json
from pathlib import Path
import subprocess
from .experiments import decode, history, record, resident_runs
from .optimization import optimize, TAGS
from .ledger import Ledger
from .pressure import memory_pressure
from .policy import policies
from .provenance import read_records

COMMANDS = ("decode", "optimize", "history")


def register(commands):
    d = commands.add_parser(
        "decode", help="analyze measured resident widths"
    ).add_subparsers(dest="op", required=True)
    for op in (
        "policies",
        "history-depth",
        "widths",
        "efficiency",
        "acceptance",
        "recommend",
    ):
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
        if op in ("policies", "history-depth", "recommend", "acceptance"):
            p.add_argument(
                "--policy-archive",
                action="store_true",
                help="VERIFY275–278 logs or attested JSON",
            )
            p.add_argument("--width", type=int)
            p.add_argument("--memory-plans", type=Path)
        if op == "acceptance":
            p.add_argument("--conditional", action="store_true")
        if op == "recommend":
            p.add_argument("--objective", choices=("throughput", "request-latency"))
        for key in ("build", "model", "config", "hardware"):
            p.add_argument("--" + key)
    o = commands.add_parser(
        "optimize", help="model opportunities from trace JSONL"
    ).add_subparsers(dest="op", required=True)
    memory = o.add_parser("memory", help="check allocation lifetimes per core")
    memory.add_argument("path", type=Path)
    memory.add_argument("--limit", type=int, default=12)
    for op in (
        "opportunities",
        "bottlenecks",
        "simulate",
        "scenario",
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
        if op == "correlate":
            p.add_argument("--compiler", type=Path)
            p.add_argument("--dispatch", type=Path)
        if op == "scenario":
            p.add_argument("--calibration", type=Path)
            p.add_argument("--context")
            p.add_argument("--scheduler")
            p.add_argument("--state", choices=("cold", "warm"))
            p.add_argument("--coverage", type=float, default=0.9)
            p.add_argument("--horizon", type=int, default=1,
                           help="number of future process pairs to cover together")
            p.add_argument(
                "--paired-savings-us",
                type=float,
                nargs="+",
                help="matched observed savings for the same window",
            )
            p.add_argument("--changes", required=True, type=Path)
        elif op == "simulate":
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
    h.add_parser("index")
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
        if args.op == "memory":
            return memory_pressure(read_records(args.path), args.limit)
        if args.op == "scenario":
            if args.calibration:
                if not args.state or args.paired_savings_us:
                    raise ValueError(
                        "calibration requires --state and excludes manual paired savings"
                    )
                args.cold = args.state == "cold"
            elif args.context or args.scheduler or args.state or args.coverage != 0.9 or args.horizon != 1:
                raise ValueError("supply --calibration")
        return optimize(
            args.path,
            args.op,
            **options(
                "fixture group calibration context scheduler cold coverage horizon annotations changes paired_savings_us compiler dispatch limit by faster stage tflops dram_gbs link_gbs"
            ),
        )
    if args.action == "decode":
        if (
            args.op in ("policies", "history-depth")
            or getattr(args, "policy_archive", False)
            or getattr(args, "memory_plans", None)
            or (
                args.op in ("recommend", "acceptance")
                and any(path.suffix in (".metrics", ".txt") for path in args.path)
                and not args.resident_archive
            )
            or getattr(args, "objective", None)
            or getattr(args, "width", None) is not None
        ):
            if args.resident_archive:
                raise ValueError("choose a single archive type")
            return policies(
                args.path,
                args.op,
                by=args.by,
                verified=args.verified,
                width=args.width,
                memory_plans=json.loads(args.memory_plans.read_text())
                if args.memory_plans
                else None,
                objective=getattr(args, "objective", None) or "throughput",
            )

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

        return decode(
            records(),
            args.op,
            by=args.by,
            conditional=getattr(args, "conditional", False),
        )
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
