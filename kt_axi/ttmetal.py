"""Read TT-Metal ops_perf_results CSV exports without accessing hardware."""
import csv
from decimal import Decimal, InvalidOperation

METRICS = {
    "kernel": "DEVICE KERNEL DURATION [ns]",
    "firmware": "DEVICE FW DURATION [ns]",
    "host": "HOST DURATION [ns]",
    **{core.lower(): f"DEVICE {core} KERNEL DURATION [ns]"
       for core in ("BRISC", "NCRISC", "TRISC0", "TRISC1", "TRISC2", "ERISC")},
    "quasar-dm": "DEVICE QUASAR_DM KERNEL DURATION [ns]",
    "quasar-trisc": "DEVICE QUASAR_NEO_TRISC KERNEL DURATION [ns]",
    "dm-fw": "DEVICE DM FW DURATION [ns]",
    "trisc-fw": "DEVICE TRISC FW DURATION [ns]",
}


def ops(lines, *, metric="kernel", device=None, op=None, limit=8):
    """Rank operation/device pairs by cumulative duration, not wall time."""
    if limit < 1 or metric not in METRICS:
        raise ValueError("expected a positive limit and a supported duration metric")
    reader = csv.DictReader(lines, strict=True)
    duration = METRICS[metric]
    required = ["OP CODE", "DEVICE ID", duration]
    totals = {}
    skipped = samples = 0
    try:
        header = reader.fieldnames or []
        if any(header.count(k) != 1 for k in required):
            raise ValueError("expected unique columns: " + ", ".join(required))
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"malformed CSV row at line {reader.line_num}")
            name, chip, raw = (row[k].strip() for k in required)
            if device is not None and chip != str(device) or op and not name.startswith(op):
                continue
            if not name or not chip or raw.lower() in ("", "-", "n/a", "nan"):
                skipped += 1
                continue
            try:
                ns = Decimal(raw)
            except InvalidOperation:
                ns = None
            if ns is None or not ns.is_finite() or ns < 0 or ns > 2**64:
                raise ValueError(f"invalid duration at line {reader.line_num}")
            key = name, chip
            count, total, peak = totals.get(key, (0, 0, 0))
            totals[key] = count + 1, total + ns, max(peak, ns)
            samples += 1
    except csv.Error as exc:
        raise ValueError(f"CSV line {reader.line_num}: {exc}") from exc
    ranked = sorted(totals, key=lambda k: (-totals[k][1], k))
    rows = []
    for name, chip in ranked[:limit]:
        n, total, peak = totals[name, chip]
        rows.append(dict(op=name, device=chip, calls=n, total_us=float(total / 1000),
                         mean_us=float(total / (1000 * n)), max_us=float(peak / 1000)))
    return dict(metric=metric, samples=samples, skipped=skipped, groups=len(totals), ops=rows)
