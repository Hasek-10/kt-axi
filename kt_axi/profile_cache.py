"""Local atomic cache for regular, immutable profiler exports."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


class CachedProfile:
    def __init__(self, stream, directory):
        self.stream = stream
        self.directory = Path(directory)

    def scan(self, scan, device, risc, zone, limit, per_core, core):
        if limit < 1:
            raise ValueError("limit must be positive")

        def signature():
            st = os.fstat(self.stream.fileno())
            return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)

        before = signature()
        key = json.dumps([1, before, device, risc, zone, core])
        path = self.directory / (hashlib.sha256(key.encode()).hexdigest() + ".json")
        try:
            info, items = json.loads(path.read_text())
            totals = {tuple(k): v for k, v in items}
        except (FileNotFoundError, ValueError, TypeError):
            info, totals = scan(self.stream, device, risc, zone, limit, True, core)
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            with NamedTemporaryFile("w", dir=self.directory, delete=False) as out:
                json.dump([info, list(totals.items())], out, separators=(",", ":"))
            try:
                if signature() != before:
                    raise ValueError("capture changed during scan")
                os.replace(out.name, path)
            finally:
                Path(out.name).unlink(missing_ok=True)
        if signature() != before:
            raise ValueError("capture changed during lookup")
        if per_core:
            return info, totals
        merged = {}
        for key, (n, cycles, peak) in totals.items():
            row = merged.setdefault(key[:3], [0, 0, 0])
            row[0] += n
            row[1] += cycles
            row[2] = max(row[2], peak)
        return dict(info, groups=len(merged)), merged
