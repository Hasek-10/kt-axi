"""Exact source and dispatch joins. Never infer identity from timing."""
from pathlib import Path
import json


def ident(r, k):
    v = r.get(k)
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"missing {k}")
    return v


def lowering(source, lowered, artifact):
    """Map compiler location IDs, allowing fusion and expansion."""
    ident({"artifact": artifact}, "artifact")
    locations = {}
    for r in source:
        loc = ident(r, "location")
        if loc in locations or loc in ("unknown", "loc(unknown)"):
            raise ValueError("ambiguous source location")
        locations[loc] = ident(r, "forge_op")
    used = set()
    ids = set()
    rows = []
    for r in lowered:
        keys = r["locations"]
        op = ident(r, "op_id")
        if (
            op in ids
            or not isinstance(keys, list)
            or not keys
            or len(set(keys)) != len(keys)
            or not set(keys) <= locations.keys()
        ):
            raise ValueError("duplicate or unresolved lowered operation")
        used.update(keys)
        ids.add(op)
        rows.append(
            dict(
                artifact=artifact,
                op_id=op,
                forge_op=" + ".join(locations[k] for k in keys),
                ttnn_op=ident(r, "ttnn_op"),
                locations=keys,
            )
        )
    if not rows or used != locations.keys():
        raise ValueError("incomplete compiler mapping")
    return rows


def read_records(path):
    with Path(path).open() as stream:
        for line in stream:
            r = json.loads(line)
            if not isinstance(r, dict):
                raise ValueError("expected object")
            yield r


def provenance(groups, compiler, dispatch):
    mapping = {}
    for r in read_records(compiler):
        key = ident(r, "artifact"), ident(r, "op_id")
        if key in mapping:
            raise ValueError("duplicate compiler mapping")
        mapping[key] = (ident(r, "forge_op"), ident(r, "ttnn_op"))
    links = {}
    used = set()
    for r in read_records(dispatch):
        if any(t in r for t in ("host_start_ns", "host_end_ns", "submit_ns")):
            clocks = [r[t] for t in ("host_start_ns", "submit_ns", "host_end_ns")]
            if not all(
                isinstance(t, int) and not isinstance(t, bool) and t >= 0
                for t in clocks
            ) or clocks != sorted(clocks):
                raise ValueError("invalid dispatch clock order")
        k = ident(r, "artifact"), ident(r, "op_id")
        if k not in mapping or mapping[k][1] != ident(r, "ttnn_op"):
            raise ValueError("compiler/runtime mismatch")
        used.add(k)
        key = tuple(
            ident(r, f) for f in ("run", "chip", "host_id", "trace_id", "replay_id")
        )
        if key in links:
            raise ValueError("ambiguous dispatch")
        links[key] = (k, ident(r, "runtime"))
    if not links or used != mapping.keys():
        raise ValueError("incomplete dispatch coverage")
    matched = set()
    n = 0
    for g, _ in groups.values():
        run = ident(g, "run")
        for s in g["spans"]:
            if s["chip"] == "host":
                continue
            key = (
                run,
                *(ident(s, f) for f in ("chip", "host_id", "trace_id", "replay_id")),
            )
            if key not in links:
                raise ValueError("unmatched device span")
            matched.add(key)
            k, runtime = links[key]
            forge, op = mapping[k]
            ident(s, "kernel")
            for field, value in dict(
                forge_op=forge, ttnn_op=op, runtime=runtime
            ).items():
                if field in s and s[field] != value:
                    raise ValueError("conflicting device label")
                s[field] = value
            n += 1
    if matched != links.keys():
        raise ValueError("missing device spans for dispatch")
    return dict(compiler_ops=len(mapping), dispatches=len(matched), linked_spans=n)
