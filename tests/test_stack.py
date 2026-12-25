"""Check the public data without importing TT-NN or opening a device."""
import csv
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_blackhole import HEADER, event

SUITE = Path(__file__).resolve().parents[1] / "benchmarks" / "tenstorrent"


def rows(name):
    with (SUITE / "results" / (name + ".csv")).open(encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


class StackTests(unittest.TestCase):
    def test_summaries(self):
        for name, count, n in [("ttnn", 60, 51), ("forge", 90, 31), ("metal", 201, None)]:
            data = rows(name)
            self.assertEqual(len(data), count)
            for row in data:
                if n:
                    self.assertEqual(int(row["n"]), n)
                values = [float(row[k]) for k in ("low", "median", "p95", "high")]
                self.assertEqual(values, sorted(values))
        self.assertEqual(sum(int(x["pairs"]) for x in rows("scan")), 19898033)
        self.assertEqual(len(rows("matched")), 18)

    def test_metal_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            files = [folder / "a.csv", folder / "b.csv"]
            for i, path in enumerate(files, 1):
                path.write_text(HEADER + event(0) + event(1350 * i, "END"))
            target = folder / "results"
            subprocess.run([sys.executable, str(SUITE / "metal.py"), *files, "--out", target,
                            "--pair", "1", "2"], check=True, cwd=SUITE.parents[1],
                           env={**os.environ, "PYTHONPATH": str(SUITE.parents[1])})
            with (target / "matched.csv").open() as stream:
                result, = csv.DictReader(stream)
                self.assertEqual(float(result["paired_pct"]), 100)
