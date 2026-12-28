"""Read structured measurements from a local ledger."""
import hashlib
import json
import re
from collections import Counter, deque

from .experiments import decode, history, record, fingerprint, resident_runs
from .scenario import check_direction, forecast
from .policy import policies
from .pressure import memory_pressure
from .instrument import DispatchRecorder
from .provenance import lowering
from .optimization import optimize
from .handoff import handoff
from .profile_cache import CachedProfile
from .ledger import Ledger
from .blackhole import compare_profiles, hotspots, regressions, zones
from .inference import calibrate, profile_sample, significance
from .ttmetal import ops
from .ttlab import stages

__all__ = [
    "DispatchRecorder",
    "forecast",
    "policies",
    "memory_pressure",
    "CachedProfile",
    "Ledger",
    "calibrate",
    "check_direction",
    "compare_profiles",
    "decode",
    "fingerprint",
    "handoff",
    "history",
    "hotspots",
    "lowering",
    "ops",
    "optimize",
    "profile_sample",
    "record",
    "regressions",
    "resident_runs",
    "results",
    "significance",
    "stages",
    "zones",
]


def results(db, *, run=None, part=None, failed=False, limit=8, fields=None,
            after=None, count_only=False, group_by=None, cursor=None):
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
    if cursor is not None:
        if after is not None or count_only or group_by:
            raise ValueError("cursor cannot be combined with after, count or group-by")
        return _page(db, cursor, limit, run, part, failed, fields)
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


def _page(db, cursor, limit, run, part, failed, fields):
    """Resume at a ledger line and row index. Check the anchor before advancing."""
    path = db.home / "runs.jsonl"
    offset = index = 0
    anchor = None
    scope = json.dumps([run, part, failed], separators=(",", ":")).encode()
    if cursor not in ("start", "tail"):
        match = re.fullmatch(r"(\d{1,18})\.(\d{1,18})\.([0-9a-f]{16})", cursor)
        if not match:
            raise ValueError("invalid cursor")
        offset, index, anchor = int(match[1]), int(match[2]), match[3]
    page = []
    token = "start"
    more = False
    if anchor and not path.exists():
        raise ValueError("missing cursor ledger")
    if path.exists():
        with path.open("rb") as stream:
            stream.seek(offset)
            while True:
                pos = stream.tell()
                line = stream.readline()
                if not line:
                    if anchor:
                        raise ValueError("stale cursor")
                    break
                stamp = hashlib.sha256(scope + line).hexdigest()[:16]
                record = json.loads(line)
                rows = record["results"] or [{}]
                if anchor and (anchor != stamp or index > len(rows)):
                    raise ValueError("ledger or filters changed since cursor")
                anchor = None
                if cursor != "tail" and (not run or record["run"] == run) and (not failed or record["failed"]):
                    for i in range(index, len(rows)):
                        row = rows[i]
                        if part and not row.get("part", "").startswith(part):
                            continue
                        if len(page) == limit:
                            more = True
                            token = f"{pos}.{i}.{stamp}"
                            break
                        item = dict(row, run=record["run"], failed=record["failed"], rc=record["rc"])
                        page.append({k: item.get(k) for k in fields} if fields else item)
                    if more:
                        break
                token = f"{pos}.{len(rows)}.{stamp}"
                index = 0
    return dict(count=len(page), more=more, cursor=token, results=page)
