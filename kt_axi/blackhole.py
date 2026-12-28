"""Stream TT-Metal Blackhole profile_log_device.csv zone events."""
import csv
from .profile_cache import CachedProfile
import re
from fractions import Fraction
from math import isfinite
from statistics import median

COLUMNS = ("PCIe slot", "core_x", "core_y", "RISC processor type", "timer_id",
           "time[cycles since reset]", "data", "run host ID", "trace id",
           "trace id counter", "zone name", "type")


def _scan(lines, device, risc, zone, limit, per_core, core=None, on_pair=None):
    """Pair inclusive zone events in export order and rank by total core cycles."""
    if isinstance(lines, CachedProfile) and on_pair is None:
        return lines.scan(_scan, device, risc, zone, limit, per_core, core)
    if limit < 1:
        raise ValueError("limit must be positive")
    lines = iter(lines)
    meta = next(lines, "").lstrip("\ufeff")
    match = re.match(r"ARCH:\s*blackhole\s*,\s*CHIP_FREQ\[MHz\]:\s*(\d+)\s*(?:,|$)", meta, re.I)
    if not match or not (mhz := int(match[1])):
        raise ValueError("expected Blackhole device profile with positive CHIP_FREQ[MHz]")
    reader = csv.reader(lines, skipinitialspace=True, strict=True)
    device = str(device) if device is not None else None
    if core is not None:
        if not re.fullmatch(r"[0-9]+,[0-9]+", core):
            raise ValueError("expected core X,Y")
        coords = tuple(core.split(","))
    pending = {}
    totals = {}
    events = ignored = missing = pairs = 0
    try:
        header = next(reader, [])
        if tuple(header[:12]) != COLUMNS:
            raise ValueError("expected profile_log_device.csv event columns")
        source_col = header.index("source file") if on_pair and "source file" in header else None
        for row in reader:
            if not row:
                continue
            if len(row) != len(header):
                raise ValueError(f"wrong column count at line {reader.line_num + 1}")
            chip, x, y, processor, timer, stamp, _, host, trace, replay, name, kind = row[:12]
            if ((core is not None and (x, y) != coords) or (device is not None and chip != device) or (risc and processor != risc)
                    or (zone and not name.startswith(zone))):
                continue
            events += 1
            if kind not in ("ZONE_START", "ZONE_END"):
                ignored += 1
                continue
            if not (chip and x and y and processor and timer and stamp.isdecimal()):
                raise ValueError(f"invalid device event at line {reader.line_num + 1}")
            tick = int(stamp)
            key = chip, x, y, processor, timer, host, trace, replay, name
            if kind == "ZONE_START":
                pending.setdefault(key, []).append(tick)
                continue
            stack = pending.get(key)
            if not stack:
                missing += 1
                continue
            elapsed = tick - stack.pop()
            if not stack:
                del pending[key]
            if elapsed < 0:
                raise ValueError(f"negative zone duration at line {reader.line_num + 1}")
            if on_pair is not None:
                on_pair(key, tick - elapsed, tick, row[source_col] if source_col is not None else "")
            group = chip, processor, name or f"timer-{timer}"
            if per_core:
                group += (x, y)
            stats = totals.setdefault(group, [0, 0, 0])
            stats[0] += 1
            stats[1] += elapsed
            stats[2] = max(stats[2], elapsed)
            pairs += 1
    except csv.Error as exc:
        raise ValueError(f"CSV line {reader.line_num + 1}: {exc}") from exc
    return dict(mhz=mhz, events=events, ignored=ignored, pairs=pairs,
                unmatched_starts=sum(map(len, pending.values())), unmatched_ends=missing,
                groups=len(totals)), totals


def zones(lines, *, device=None, risc=None, zone=None, limit=8):
    """Rank inclusive zone totals by device, processor and zone."""
    info, totals = _scan(lines, device, risc, zone, limit, False)
    mhz = info["mhz"]
    ranked = sorted(totals, key=lambda k: (-totals[k][1], k))
    rows = []
    for key in ranked[:limit]:
        calls, cycles, peak = totals[key]
        rows.append(dict(device=key[0], risc=key[1], zone=key[2], calls=calls,
                         cycles=cycles, mean_us=round(cycles / calls / mhz, 6),
                         max_us=round(peak / mhz, 6)))
    return dict(**info, zones=rows)


def _time(stats, mhz, metric):
    calls, cycles, peak = stats
    if metric == "mean":
        return cycles / calls / mhz
    if metric == "max":
        return peak / mhz
    if metric == "total":
        return cycles / mhz
    raise ValueError("expected mean, max or total")


def _identity(key):
    item = dict(device=key[0], risc=key[1], zone=key[2])
    if len(key) == 5:
        item.update(x=key[3], y=key[4])
    return item


def hotspots(lines, *, device=None, risc=None, zone=None, metric="mean", limit=8):
    """Compare each core to its device-local peers executing the same zone."""
    if metric not in ("mean", "max", "total"):
        raise ValueError("expected mean, max or total")
    info, totals = _scan(lines, device, risc, zone, limit, True)
    times = {}
    groups = {}
    for key, stats in totals.items():
        times[key] = _time(stats, info["mhz"], metric)
        groups.setdefault(key[:3], []).append(times[key])
    centers = {k: median(v) for k, v in groups.items()}
    ranked = sorted(times, key=lambda k: (-times[k], k))
    rows = []
    for key in ranked[:limit]:
        center = centers[key[:3]]
        rows.append(dict(**_identity(key), calls=totals[key][0], us=round(times[key], 6),
                         cores=len(groups[key[:3]]), median_us=round(center, 6),
                         ratio=round(times[key] / center, 4) if center else None))
    return dict(**info, metric=metric, hotspots=rows)


def _aligned(before, after, device, risc, zone, core, per_core, metric, limit):
    if metric not in ("mean", "max", "total"):
        raise ValueError("expected mean, max or total")
    def read(stream):
        info, totals = _scan(stream, device, risc, zone, limit, per_core or core is not None, core)
        if info["unmatched_starts"] or info["unmatched_ends"]:
            raise ValueError("unmatched events in profile selection")
        if not totals:
            raise ValueError("empty profile selection")
        return info["mhz"], totals

    a_mhz, a = read(before)
    b_mhz, b = read(after)
    common = a.keys() & b.keys()
    if not common:
        raise ValueError("no matching profile groups")
    return a_mhz, a, b_mhz, b, common


def compare_profiles(before, after, *, device=None, risc=None, zone=None, core=None,
                     per_core=False, metric="mean", limit=8):
    """Align complete profiles before limiting by absolute change in microseconds."""
    a_mhz, a, b_mhz, b, common = _aligned(
        before, after, device, risc, zone, core, per_core, metric, limit)
    changes = {}
    for key in common:
        left = _time(a[key], a_mhz, metric)
        right = _time(b[key], b_mhz, metric)
        changes[key] = right - left
    ranked = sorted(common, key=lambda k: (-abs(changes[k]), k))
    ranked.extend(sorted(a.keys() ^ b.keys()))
    rows = []
    for key in ranked[:limit]:
        left = _time(a[key], a_mhz, metric) if key in a else None
        right = _time(b[key], b_mhz, metric) if key in b else None
        delta = changes.get(key)
        rows.append(dict(**_identity(key), a_calls=a[key][0] if key in a else 0,
                         b_calls=b[key][0] if key in b else 0,
                         a_us=round(left, 6) if left is not None else None,
                         b_us=round(right, 6) if right is not None else None,
                         delta_us=round(delta, 6) if delta is not None else None,
                         pct=round(delta / left * 100, 4) if delta is not None and left else None))
    return dict(metric=metric, a_mhz=a_mhz, b_mhz=b_mhz, matched=len(common),
                added=len(b)-len(common), removed=len(a)-len(common), changes=rows)


def regressions(before, after, *, device=None, risc=None, zone=None, core=None,
                per_core=False, metric="mean", limit=8, min_percent=5, min_us=0.1, min_calls=1):
    """Flag positive changes meeting both thresholds before limiting output."""
    if not all(isfinite(v) and v >= 0 for v in (min_percent, min_us)):
        raise ValueError("thresholds must be finite and nonnegative")
    if type(min_calls) is not int or min_calls < 1:
        raise ValueError("min_calls must be a positive integer")
    a_mhz, a, b_mhz, b, common = _aligned(
        before, after, device, risc, zone, core, per_core, metric, limit)
    relative = Fraction(str(min_percent)) / 100
    absolute = Fraction(str(min_us))

    def duration(stats, mhz):
        calls, cycles, peak = stats
        return Fraction(peak if metric == "max" else cycles,
                        mhz * (calls if metric == "mean" else 1))

    eligible = 0
    hits = []
    for key in common:
        if min(a[key][0], b[key][0]) < min_calls:
            continue
        if metric == "total" and a[key][0] != b[key][0]:
            continue
        base = duration(a[key], a_mhz)
        candidate = duration(b[key], b_mhz)
        if not base:
            continue
        eligible += 1
        delta = candidate - base
        if delta > 0 and delta >= absolute and delta >= base * relative:
            hits.append((delta, key, base, candidate))
    if not eligible:
        raise ValueError("no eligible groups with positive baseline and sufficient comparable calls")
    hits.sort(key=lambda item: (-item[0], item[1]))
    rows = []
    for delta, key, base, candidate in hits[:limit]:
        rows.append(dict(**_identity(key), a_calls=a[key][0], b_calls=b[key][0],
                         a_us=round(float(base), 6), b_us=round(float(candidate), 6),
                         delta_us=round(float(delta), 6), pct=round(float(100 * delta / base), 4)))
    return dict(metric=metric, min_percent=min_percent, min_us=min_us, min_calls=min_calls,
                eligible=eligible, skipped=len(common)-eligible, added=len(b)-len(common),
                removed=len(a)-len(common), flagged=len(hits), regressions=rows)
