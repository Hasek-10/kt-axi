"""Offline trace ingestion, fixed-order dependency replay and Perfetto export."""
from collections import defaultdict
from pathlib import Path
from statistics import mean
import json
import math

from .clock_pages import decode, blackhole_groups


def register(commands):
    parser = commands.add_parser("trace", help="inspect timestamped groups from a benchmark")
    actions = parser.add_subparsers(dest="op", required=True)
    for op, description in {
        "capture":"normalize runner JSONL or stdin, without claiming hardware",
        "timeline":"write Chrome trace JSON for Perfetto",
        "critical-path":"estimate exposed time if a stage were free",
        "stalls":"rank marked wait spans in lane microseconds",
        "utilization":"show measured busy, wait and unclassified coverage",
        "compare":"compare matching groups in two captures",
    }.items():
        p = actions.add_parser(op, help=description)
        p.add_argument("path", type=Path, help="JSONL file or - for stdin")
        p.add_argument("--rows", type=int)
        p.add_argument("--chips", default="all", help="all or required comma-separated device set")
        p.add_argument("--fixture")
        p.add_argument("--group", type=int)
        if op in ("capture", "timeline"):
            p.add_argument("-o", "--output", required=True, type=Path, help="new file")
        if op == "capture":
            p.add_argument("--run-id",help="preserve Blackhole dispatch keys for this run")
            p.add_argument("--zone-prefix")
            p.add_argument("--input", choices=["jsonl", "blackhole"],default="jsonl")
        if op == "timeline":
            p.add_argument("--format", choices=["perfetto"], default="perfetto")
        if op == "compare":
            p.add_argument("candidate", type=Path)
        if op in ("critical-path", "stalls", "compare", "utilization"):
            p.add_argument("--limit", type=int, default=12)
        if op in ("stalls", "utilization"):
            p.add_argument("--by", choices=["core","chip","stage","layer"],
                           default="core" if op=="utilization" else "layer")


def number(x):
    return type(x) in (int,float) and math.isfinite(x) and x >= 0


def graph(g):
    if (not isinstance(g["fixture"],str) or not g["fixture"] or type(g["group"]) is not int
            or g["group"] < 0 or type(g["rows"]) is not int or g["rows"] < 1
            or not isinstance(g["spans"],list) or not g["spans"]):
        raise ValueError("invalid group identity or empty spans")
    if "committed" in g and (type(g["committed"]) is not int or not 1 <= g["committed"] <= g["rows"]):
        raise ValueError("invalid committed count")
    if g.get("relative_error_us") is not None and not number(g["relative_error_us"]):
        raise ValueError("invalid relative clock error")
    errors = g.get("clock_error_us",{})
    if not isinstance(errors,dict) or not all(number(v) for v in errors.values()):
        raise ValueError("invalid clock error")
    lanes, ends, order = {}, {}, []
    for s in g["spans"]:
        if (not isinstance(s,dict) or not all(isinstance(s[k],str) and s[k] for k in ("chip","core","id","stage"))
                or s["id"] in ends or not number(s["start"]) or not number(s["end"])
                or s["end"] < s["start"] or s["kind"] not in ("work","wait","boundary")
                or type(s["layer"]) is not int or not isinstance(s.get("after",[]),list)):
            raise ValueError("invalid span or duplicate id")
        lane = s["chip"],s["core"]
        deps = set(s.get("after",[]))
        if lane in lanes:
            deps.add(lanes[lane])
        if not deps <= ends.keys():
            raise ValueError("missing or forward dependency, supply topological order")
        gap = s["start"]-max((ends[k] for k in deps),default=0)
        if gap < 0:
            raise ValueError("overlapping lane or dependency ends after consumer start")
        until = s.get("until",[])
        if (not isinstance(until,list) or not set(until) <= ends.keys()
                or until and s["kind"] != "wait" or any(ends[k]>s["end"] for k in until)):
            raise ValueError("invalid completion dependency")
        order.append((s,deps,gap))
        lanes[lane] = s["id"]
        ends[s["id"]] = s["end"]
    if max(ends.values()) <= 0:
        raise ValueError("empty time window")
    return order


def finish(order, free, fraction=1.0, by="stage"):
    ends, baseline = {}, {}
    for s,deps,gap in order:
        start = max((ends[k] for k in deps),default=0)+gap
        exposure = s["start"]
        for parent in s.get("until",[]):
            start = max(start,ends[parent])
            exposure = max(exposure,baseline[parent])
        ends[s["id"]] = start + (s["end"]-exposure) * (1-fraction if s[by] == free else 1)
        baseline[s["id"]] = s["end"]
    return max(ends.values())


def read(path, args):
    import sys
    from contextlib import nullcontext
    groups = {}
    with (nullcontext(sys.stdin) if str(path)=="-" else path.open()) as stream:
        if getattr(args,"input",None) == "blackhole":
            if not args.rows or not args.fixture or args.group is not None:
                raise ValueError("Blackhole import needs --rows and --fixture, no --group")
            captures = blackhole_groups(stream, args.rows, args.fixture,
                                         getattr(args, "run_id", None), getattr(args, "zone_prefix", None))
            groups = {(g["fixture"],0):(g,graph(g)) for g in captures}
            chips = {g["spans"][0]["chip"] for g,_ in groups.values()}
            if not groups or args.chips!="all" and set(args.chips.split(","))!=chips:
                raise ValueError("empty or incomplete Blackhole export")
            return groups
        if getattr(args,"run_id",None) or getattr(args,"zone_prefix",None):
            raise ValueError("run-id and zone-prefix require Blackhole input")
        for i,line in enumerate(stream,1):
            try:
                raw = json.loads(line)
                if not isinstance(raw,dict):
                    raise ValueError("expected a group object")
                g = decode(raw) if "pages" in raw else raw
                if "experiment" in raw:
                    from .experiments import normalize
                    run = normalize(raw["experiment"])
                    if run["fixture"] != g["fixture"] or run["width"] != g["rows"]:
                        raise ValueError("trace experiment identity mismatch")
                    g["experiment"] = run
                order = graph(g)
                key = g["fixture"],g["group"]
                chips = {s["chip"] for s in g["spans"]}-{"host"}
                if args.rows is not None and args.rows != g["rows"]:
                    raise ValueError("row count mismatch")
                if args.chips != "all" and set(args.chips.split(",")) != chips:
                    raise ValueError("chip set mismatch")
                if args.fixture is not None and key[0] != args.fixture or args.group is not None and key[1] != args.group:
                    continue
                if key in groups:
                    raise ValueError("duplicate fixture/group")
                groups[key] = g,order
            except (KeyError,TypeError,ValueError,IndexError) as exc:
                raise ValueError(f"{path} line {i}: {exc}") from exc
    if not groups:
        raise ValueError("no matching groups")
    return groups


def timeline(groups):
    events, lanes, processes = [], {}, {}
    # Quantize absolute boundaries once. Importers convert timestamps and
    # durations independently to nanoseconds, which can otherwise overlap.
    offset = 0
    def ns(us):
        return offset + round(us*1000)

    for (fixture,group),(g,order) in groups.items():
        by_id = {}
        # Perfetto orders connected slices by their start. Anchor a receive
        # at its dependent multicast, since waits may begin before peers send.
        consumers = {(s["chip"],s["layer"],s["stage"]):s for s,_,_ in order}

        for s,_,_ in order:
            chip = s["chip"]
            key = (chip,s["core"])
            if chip not in processes:
                processes[chip] = len(processes)+1
                events.append(dict(ph="M",name="process_name",pid=processes[chip],tid=0,
                                   args=dict(name="host" if chip=="host" else "chip "+chip)))
            pid = processes[chip]
            if key not in lanes:
                lanes[key] = len(lanes)+1
                events.append(dict(ph="M",name="thread_name",pid=pid,tid=lanes[key],args=dict(name=s["core"])))
            loc = dict(pid=pid,tid=lanes[key])
            args = dict(fixture=fixture, group=group, layer=s["layer"], span=s["id"], generation=g.get("generation"),
                        alignment=g.get("source","input"), relative_error_us=g.get("relative_error_us"),
                        clock_error_us=g.get("clock_error_us",{}).get(chip,0))
            events.append(dict(**loc, ph="X", name=s["stage"], cat=s["kind"],
                               ts=ns(s["start"])/1000, dur=(ns(s["end"])-ns(s["start"]))/1000, args=args))
            for parent in s.get("after",[])+s.get("until",[]):
                source, anchor = by_id[parent]
                flow = dict(name="depends",cat="dependency",id=len(events))
                events.append(dict(**source,**flow,ph="s",ts=anchor/1000))
                target = max(ns(s["start"]),ns(s["end"])-1) if parent in s.get("until",[]) else ns(s["start"])
                if parent in s.get("until",[]) and g.get("source")=="hub-exchange":
                    nxt = "low_rank_multicast" if s["stage"]=="x12_arrivals" else "projection_multicast"
                    target = ns(consumers[chip,s["layer"],nxt]["start"])
                events.append(dict(**loc,**flow,ph="f",bp="e",ts=target/1000))
            # Perfetto slices are half-open. Keep arrows inside their spans.
            by_id[s["id"]] = loc,max(ns(s["start"]),ns(s["end"])-2)
        offset = ns(durations(order))+100000
    return dict(traceEvents=events,displayTimeUnit="us")


def durations(order):
    return max(s["end"] for s,_,_ in order)


def inventory(g):
    return (g["rows"],g.get("committed"),g.get("source"),g.get("generation"),
            {(s["chip"],s["core"]) for s in g["spans"]})


def execute(args):
    if getattr(args,"limit",1) <= 0:
        raise ValueError("limit must be positive")
    groups = read(args.path,args)
    count = len(groups)
    meta = dict(groups=count, mean_group_us=round(mean(durations(o) for _,o in groups.values()),3),
                max_clock_error_us=round(max((v for g,_ in groups.values()
                                              for v in g.get("clock_error_us",{}).values()),default=0),3))
    bounds = [g["relative_error_us"] for g,_ in groups.values() if g.get("relative_error_us") is not None]
    if bounds:
        meta["aligned_groups"] = len(bounds)
        meta["max_interchip_error_us"] = round(max(bounds),3)
    fallback = sum(g.get("source")=="host-bracket-only" for g,_ in groups.values())
    if fallback:
        meta["unaligned_groups"] = fallback
        meta["warning"] = "inconsistent exchange clocks, local durations only for unaligned groups"
    if args.op in ("capture","timeline"):
        if args.op == "timeline":
            data = json.dumps(timeline(groups),allow_nan=False,separators=(",",":"))
        else:
            data = "".join(json.dumps(g,allow_nan=False,separators=(",",":"))+"\n" for g,_ in groups.values())
        with args.output.open("x") as stream:
            stream.write(data)
        return dict(**meta,spans=sum(len(o) for _,o in groups.values()),output=str(args.output))
    if args.op == "compare":
        other = read(args.candidate,args)
        if groups.keys()!=other.keys() or any(inventory(groups[k][0])!=inventory(other[k][0]) for k in groups):
            raise ValueError("unmatched groups, rows, committed counts, source or lanes")
        tagged = sum("experiment" in g for g,_ in groups.values())
        if tagged or any("experiment" in g for g,_ in other.values()):
            for key,(g,_) in groups.items():
                a,b = g.get("experiment"),other[key][0].get("experiment")
                if (not a or not b or a["reason"] or b["reason"] or
                        any(a[k]!=b[k] for k in ("fingerprint","reference","tokens"))):
                    raise ValueError("trace experiment fingerprint or output mismatch")
            meta["parity"] = "matched experiment and output"
        else:
            meta["parity"] = "unverified"
        diff = defaultdict(float)
        gains = []
        for k,(_,order) in groups.items():
            gains.append(durations(order)-durations(other[k][1]))
            for sign, seq in [(1,order),(-1,other[k][1])]:
                for s,_,_ in seq:
                    diff[s["stage"]] += sign*(s["end"]-s["start"])
        return dict(**meta,mean_saved_us=round(mean(gains),3),faster=sum(x>0 for x in gains),
                    stages=[dict(stage=k,lane_us_saved_per_group=round(v/count,3) or 0.0)
                            for k,v in sorted(diff.items(),key=lambda x:-abs(x[1]))[:args.limit]])
    if args.op == "critical-path":
        groups = {k:v for k,v in groups.items() if v[0].get("source")!="host-bracket-only"}
        if not groups:
            raise ValueError("no aligned groups for dependency replay")
        count = len(groups)
        meta["modeled_groups"] = count
        savings = defaultdict(float)
        for g,order in groups.values():
            for stage in sorted({s["stage"] for s,_,_ in order}):
                savings[stage] += max(0,durations(order)-finish(order,stage))
        return dict(**meta,model="fixed order and gaps, zero one stage across all lanes",
                    stages=[dict(stage=k,modeled_us_saved=round(v/count,3) or 0.0)
                            for k,v in sorted(savings.items(),key=lambda x:-x[1])[:args.limit]])

    totals = defaultdict(lambda:dict(work=0.,wait=0.,boundary=0.))
    budgets = defaultdict(float)
    for _,order in groups.values():
        seen = set()
        for s,_,_ in order:
            lane = (s["chip"],s["core"])
            key = "/".join(lane) if args.by=="core" else s[args.by]
            totals[key][s["kind"]] += s["end"]-s["start"]
            seen.add((key,lane))
        window = durations(order)
        for key,lane in seen:
            budgets[key] += window
    rows = []
    for key,t in sorted(totals.items()):
        if args.op=="stalls":
            if t["wait"]:
                rows.append({args.by:key, "wait_lane_us_per_group":round(t["wait"]/count,3)})
        else:
            rows.append({args.by:key, **{("marked_work" if k=="work" else k)+"_pct":round(100*v/budgets[key],3) for k,v in t.items()},
                         "unobserved_pct":round(100*(1-sum(t.values())/budgets[key]),3)})
    rows.sort(key=lambda r:-r["wait_pct" if args.op=="utilization" else "wait_lane_us_per_group"])
    if args.op == "utilization":
        meta["coverage"] = "marked lane time only, unclassified intervals may include work"
    return dict(**meta,matched=len(rows),results=rows[:args.limit])
