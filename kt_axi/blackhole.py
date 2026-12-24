"""Stream TT-Metal Blackhole profile_log_device.csv zone events."""
import csv
import re

COLUMNS = ("PCIe slot", "core_x", "core_y", "RISC processor type", "timer_id",
           "time[cycles since reset]", "data", "run host ID", "trace id",
           "trace id counter", "zone name", "type")


def zones(lines, *, device=None, risc=None, zone=None, limit=8):
    """Pair inclusive zone events in export order and rank by total core cycles."""
    if limit < 1:
        raise ValueError("limit must be positive")
    lines = iter(lines)
    meta = next(lines, "").lstrip("\ufeff")
    match = re.match(r"ARCH:\s*blackhole\s*,\s*CHIP_FREQ\[MHz\]:\s*(\d+)\s*(?:,|$)", meta, re.I)
    if not match or not (mhz := int(match[1])):
        raise ValueError("expected Blackhole device profile with positive CHIP_FREQ[MHz]")
    reader = csv.reader(lines, skipinitialspace=True, strict=True)
    device = str(device) if device is not None else None
    pending = {}
    totals = {}
    events = ignored = missing = pairs = 0
    try:
        header = next(reader, [])
        if tuple(header[:12]) != COLUMNS:
            raise ValueError("expected profile_log_device.csv event columns")
        for row in reader:
            if not row:
                continue
            if len(row) != len(header):
                raise ValueError(f"wrong column count at line {reader.line_num + 1}")
            chip, x, y, processor, timer, stamp, _, host, trace, replay, name, kind = row[:12]
            if ((device is not None and chip != device) or (risc and processor != risc)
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
            group = chip, processor, name or f"timer-{timer}"
            stats = totals.setdefault(group, [0, 0, 0])
            stats[0] += 1
            stats[1] += elapsed
            stats[2] = max(stats[2], elapsed)
            pairs += 1
    except csv.Error as exc:
        raise ValueError(f"CSV line {reader.line_num + 1}: {exc}") from exc
    ranked = sorted(totals, key=lambda k: (-totals[k][1], k))
    rows = []
    for key in ranked[:limit]:
        calls, cycles, peak = totals[key]
        rows.append(dict(device=key[0], risc=key[1], zone=key[2], calls=calls,
                         cycles=cycles, mean_us=round(cycles / calls / mhz, 6),
                         max_us=round(peak / mhz, 6)))
    return dict(mhz=mhz, events=events, ignored=ignored, pairs=pairs,
                unmatched_starts=sum(map(len, pending.values())), unmatched_ends=missing,
                groups=len(totals), zones=rows)
