"""Read structured measurements from a local ledger."""
import re
from collections import Counter, deque

from .ttmetal import ops
from .ttlab import stages

__all__ = ["ops", "results", "stages"]


def results(db, *, run=None, part=None, failed=False, limit=8, fields=None,
            after=None, count_only=False, group_by=None):
    if sum((fields is not None, count_only, group_by is not None)) > 1:
        raise ValueError("choose one of fields, count or group-by")
    if group_by is not None and group_by not in ("part", "run", "failed", "eq"):
        raise ValueError("group by part, run, failed or eq")
    groups = Counter()
    waiting = after is not None
    if limit <= 0:
        raise ValueError("limit must be positive")
    if fields is not None and (not fields or len(set(fields)) != len(fields)
                               or any(not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", k) for k in fields)):
        raise ValueError("expected unique comma-separated field names")
    recent = deque(maxlen=limit)
    count = 0
    known = {"run", "failed", "rc", "part", "rows", "us", "cycles", "eq"}
    for record in db.records():
        if waiting:
            waiting = record["run"] != after
            continue
        if run and record["run"] != run or failed and not record["failed"]:
            continue
        for row in record["results"] or [{}]:
            if part and not row.get("part", "").startswith(part):
                continue
            item = dict(row, run=record["run"], failed=record["failed"], rc=record["rc"])
            if group_by:
                groups[item.get(group_by)] += 1
            elif not count_only:
                known.update(item)
                recent.append(item)
            count += 1
    if waiting:
        raise ValueError("unknown cursor run")
    if count_only:
        return dict(count=count)
    if group_by:
        return dict(count=count, groups=len(groups),
                    breakdown=[{group_by: key, "count": n} for key, n in groups.most_common(limit)])
    if fields is not None and count:
        unknown = set(fields) - known
        if unknown:
            raise ValueError("unknown fields: " + ", ".join(sorted(unknown)))
    response = dict(count=count, results=[{k: row.get(k) for k in fields} if fields else row for row in recent])
    if count > limit:
        response["help"] = f"Repeat with --limit {count} for all matching rows"
    return response
