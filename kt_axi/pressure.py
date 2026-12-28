"""Check half-open memory lifetimes independently for each chip/core/pool."""
from collections import defaultdict
from .trace import number


def memory_pressure(records, limit=12):
    if limit < 1:
        raise ValueError("positive limit required")
    spaces = defaultdict(list)
    for r in records:
        if not isinstance(r, dict):
            raise ValueError("invalid allocation")
        key = tuple(r[k] for k in ("chip", "core", "pool"))
        if not all(isinstance(x, str) and x for x in (*key, r["id"])):
            raise ValueError("invalid memory identity")
        if not all(
            isinstance(r[k], int) and not isinstance(r[k], bool) and r[k] > 0
            for k in ("capacity", "bytes")
        ):
            raise ValueError("invalid byte count")
        if "offset" in r and (
            not isinstance(r["offset"], int)
            or isinstance(r["offset"], bool)
            or r["offset"] < 0
        ):
            raise ValueError("invalid offset")
        if not number(r["start"]) or not number(r["end"]) or r["start"] >= r["end"]:
            raise ValueError("invalid lifetime")
        spaces[key].append(r)
    if not spaces:
        raise ValueError("empty allocation plan")
    rows = []
    for (chip, core, pool), items in spaces.items():
        capacity = items[0]["capacity"]
        if len({x["id"] for x in items}) != len(items) or any(
            x["capacity"] != capacity for x in items
        ):
            raise ValueError("duplicate id or inconsistent capacity")
        placed = "offset" in items[0]
        if any(("offset" in x) != placed for x in items):
            raise ValueError("partial placement")
        live = {}
        peak = used = high = 0
        largest = capacity
        collision = False
        events = sorted(
            (r[k], kind, r["id"], r)
            for r in items
            for kind, k in enumerate(("end", "start"))
        )
        for t, kind, name, r in events:
            if not kind:
                used -= live.pop(name)["bytes"]
                continue
            live[name] = r
            used += r["bytes"]
            if used > peak:
                peak = used
                at = t
            if placed:
                prev = gap = 0
                for x in sorted(live.values(), key=lambda b: b["offset"]):
                    left = x["offset"]
                    collision |= left < prev
                    gap = max(gap, left - prev)
                    prev = max(prev, left + x["bytes"])
                largest = min(largest, max(gap, capacity - prev))
                high = max(high, prev)
        excess = max(0, peak - capacity, high - capacity)
        rows.append(
            dict(
                chip=chip,
                core=core,
                pool=pool,
                capacity=capacity,
                peak_bytes=peak,
                peak_at=at,
                headroom=capacity - peak,
                excess=excess,
                collision=collision if placed else None,
                min_largest_free=largest if placed else None,
                status="overflow"
                if excess
                else "overlap"
                if collision
                else "fits"
                if placed
                else "capacity_only",
            )
        )
    rows.sort(key=lambda r: (r["status"] not in ("overflow", "overlap"), r["headroom"]))
    return dict(
        spaces=len(rows),
        failed=sum(r["status"] in ("overflow", "overlap") for r in rows),
        memory=rows[:limit],
    )
