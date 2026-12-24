"""Read structured measurements from a local ledger."""
from collections import deque
import re


def results(db, *, run=None, part=None, failed=False, limit=8, fields=None):
    if limit <= 0:
        raise ValueError("limit must be positive")
    if fields is not None and (not fields or len(set(fields)) != len(fields)
                               or any(not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", k) for k in fields)):
        raise ValueError("expected unique comma-separated field names")
    recent = deque(maxlen=limit)
    count = 0
    known = {"run", "failed", "rc", "part", "rows", "us", "cycles", "eq"}
    for record in db.records():
        if run and record["run"] != run or failed and not record["failed"]:
            continue
        for row in record["results"] or [{}]:
            if part and not row.get("part", "").startswith(part):
                continue
            item = dict(row, run=record["run"], failed=record["failed"], rc=record["rc"])
            known.update(item)
            recent.append(item)
            count += 1
    if fields is not None and count:
        unknown = set(fields) - known
        if unknown:
            raise ValueError("unknown fields: " + ", ".join(sorted(unknown)))
    response = dict(count=count, results=[{k: row.get(k) for k in fields} if fields else row for row in recent])
    if count > limit:
        response["help"] = f"Repeat with --limit {count} for all matching rows"
    return response
