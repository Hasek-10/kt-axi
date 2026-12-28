"""Decode sampled four-row hub pages. All positions are microseconds from group start."""
import math

HOST = ("draft", "stage_tokens", "prepare", "ple_position", "guard", "replay",
        "return", "readback", "sample_commit_emit")
TAIL = ("u_ready", "u_multicast", "gr_sums", "x12_submit", "x12_arrivals",
        "low_rank_multicast", "z_partials", "block_ready", "local_copy",
        "projection_submit", "projection_arrivals", "projection_multicast", "projection_done")
ORDER = (8, 9, 10, 11, 17, 12, 13, 14, 15, 16, 18, 19, 20, 21)


def decode(raw):
    h, chips, clocks, pages = (raw[k] for k in ("host_ns", "chips", "mhz", "pages"))
    if (raw["rows"] != 4 or len(h) != 10 or not all(type(t) is int for t in h)
            or sorted(h) != h or len(chips) != 4 or len(set(chips)) != 4
            or not all(type(c) is int and c >= 0 for c in chips)):
        raise ValueError("expected ordered host events and four chip ids")
    qsa = set(raw["qsa"])
    if len(qsa) != 12 or not qsa <= set(range(1, 48)):
        raise ValueError("invalid QSA schedule")
    spans, errors = [], {}
    host = [(t-h[0])/1000 for t in h]

    def add(chip, core, stage, start, end, layer=-1, kind="boundary", after=None):
        if end < start:
            raise ValueError(f"out-of-order stamp at {layer} {stage}")
        name = str(len(spans))
        spans.append(dict(id=name, chip=str(chip), core=core, stage=stage, start=start,
                          end=end, layer=layer, kind=kind, after=after or []))
        return name

    for i in range(5):
        launch = add("host", "driver", HOST[i], host[i], host[i+1])
    ends = []
    for chip, mhz, p in zip(chips, clocks, pages, strict=True):
        if (not math.isfinite(mhz) or mhz <= 0 or len(p) != 54
                or any(len(row) != 22 or row[1] != i+1 or
                       any(type(t) is not int or not 0 <= t < 2**32 for t in row)
                       for i, row in enumerate(p))):
            raise ValueError("bad clock rate or missing marker page")
        # A synchronized replay encloses all stamps. Offset is an interval, not a point.
        duration = ((p[-1][0]-p[0][0]) % 2**32)/mhz
        slack = host[6]-host[5]-duration
        if duration <= 0 or slack < 0 or (host[6]-host[5])*mhz >= 2**32:
            raise ValueError("device markers outside host bracket or ambiguous clock wrap")
        errors[str(chip)] = slack/2

        def at(tick):
            return host[5]+slack/2+((tick-p[0][0]) % 2**32)/mhz

        for i in range(1, 54):
            layer = i-4 if 5 <= i <= 51 else (0 if i == 3 else -1)
            stage = {1:"marker", 2:"embed", 3:"gdn", 4:"ple", 52:"lm_head", 53:"marker"}.get(
                i, "qsa" if layer in qsa else "gdn")
            start, end = at(p[i-1][0]), at(p[i][0])
            if 5 <= i <= 50 and layer+1 not in qsa:
                cuts = [at(p[i][j]) for j in ORDER]
                if any(a >= b for a,b in zip(cuts, cuts[1:])):
                    raise ValueError("stale tail stamps")
                add(chip, "hub0", stage+"_through_residual", start, cuts[0], layer)
                for name, a, b in zip(TAIL, cuts, cuts[1:]):
                    kind = "wait" if name.endswith("_arrivals") else "boundary"
                    add(chip, "hub0", name, a, b, layer, kind)
                start, stage = cuts[-1], "finish"
            last = add(chip, "hub0", stage, start, end, layer, after=[launch] if i == 1 else [])
        ends.append(last)
    for i in range(6, 9):
        add("host", "driver", HOST[i], host[i], host[i+1], after=ends if i == 6 else [])
    relative = align(spans, errors)
    return dict(fixture=raw["fixture"], group=raw["group"], rows=4, committed=raw["committed"],
                clock_error_us=errors, relative_error_us=relative, spans=spans, source="hub-exchange" if relative is not None else "host-bracket-only")


def align(spans, errors):
    """Bound offsets with all-rank entry-before-return constraints.

    D[i,j] bounds offset[i]-offset[j]. Both extreme schedules relative to
    the reference are feasible, so their midpoint is also feasible.
    """
    devices = sorted(errors)
    nodes = devices+["host"]
    d = {(i,j): (0 if i==j else math.inf) for i in nodes for j in nodes}
    for c in devices:
        d[c,"host"] = d["host",c] = errors[c]
    index = {(s["chip"],s["layer"],s["stage"]):s for s in spans}
    for (c,l,name),s in index.items():
        if name not in ("x12_arrivals","projection_arrivals"):
            continue
        ready = "gr_sums" if name=="x12_arrivals" else "local_copy"
        s["until"] = []
        for peer in devices:
            if peer != c:
                producer = index[peer,l,ready]
                d[peer,c] = min(d[peer,c],s["end"]-producer["end"])
                s["until"].append(producer["id"])
    for k in nodes:
        for i in nodes:
            for j in nodes:
                d[i,j] = min(d[i,j],d[i,k]+d[k,j])
    if any(d[i,i]<0 for i in nodes):
        # Retain valid local measurements, never infer inter-chip dependencies
        # when the clocks cannot be reconciled by a constant offset.
        for s in spans:
            s.pop("until", None)
        return None
    ref = devices[0]
    mid = {i:(d[i,ref]-d[ref,i])/2 for i in nodes}
    relative = max(d[i,j]-mid[i]+mid[j] for i in devices for j in devices)
    for c in devices:
        shift = mid[c]-mid["host"]
        errors[c] = max(d[c,"host"]-shift,d["host",c]+shift)
    for s in spans:
        shift = mid[s["chip"]]-mid["host"]
        for key in ("start","end"):
            s[key] = round(s[key]+shift,6)
    spans.sort(key=lambda s:s["end"])
    return relative


def blackhole_groups(stream, rows, fixture, run=None, zone=None):
    """One local clock domain per chip. Use exclusive innermost zone coverage."""
    from .blackhole import _scan
    from collections import defaultdict
    events = defaultdict(list)

    def observe(key, start, end, source):
        chip, x, y, risc, timer, host, trace, replay, name = key
        if end > start:
            events[chip].append((start,-end,f"{x},{y}/{risc}",name or "timer-"+timer,host,trace,replay,source.rsplit("/",1)[-1]))

    info,_ = _scan(stream,None,None,zone,1,True,on_pair=observe)
    if info["unmatched_starts"] or info["unmatched_ends"]:
        raise ValueError("incomplete device zones")
    for chip, data in sorted(events.items()):
        origin = min(data)[0]
        stacks, spans = defaultdict(list), []

        def emit(lane, right):
            if not stacks[lane]:
                return
            name, left, end, labels = stacks[lane][-1]
            if right > left:
                spans.append(dict(id=str(len(spans)),chip=chip,core=lane,layer=-1,stage=name,
                                  kind="boundary",start=(left-origin)/info["mhz"],
                                  end=(right-origin)/info["mhz"],**labels))
            stacks[lane][-1][1] = right

        def pop(lane):
            end = stacks[lane][-1][2]
            emit(lane,end)
            stacks[lane].pop()
            if stacks[lane]:
                stacks[lane][-1][1] = end

        for start, negative, lane, name, host, trace, replay, source in sorted(data):
            stack = stacks[lane]
            while stack and stack[-1][2] <= start:
                pop(lane)
            if stack and stack[-1][2] < -negative:
                raise ValueError("crossing RISC zones")
            emit(lane,start)
            labels={}
            if run:
                labels=dict(host_id=host,trace_id=trace or "-",replay_id=replay or "-")
                if source:labels["kernel"]=source
            stack.append([name,start,-negative,labels])
        for lane in stacks:
            while stacks[lane]:
                pop(lane)
        yield dict(fixture=fixture+"/chip-"+chip,group=0,rows=rows,spans=spans,source="blackhole-local",**({"run":run} if run else {}))
