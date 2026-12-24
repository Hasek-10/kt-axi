import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from kt_axi.api import hotspots, compare_profiles
from test_blackhole import HEADER, event


def span(cycles, **kwargs):
    return event(0, **kwargs) + event(cycles, "END", **kwargs)


def profile(text, mhz=1350):
    return io.StringIO(HEADER.replace("1350", str(mhz)) + text)


class Hotspots(unittest.TestCase):
    def test_peers(self):
        text = span(1350) + span(4050, x=2) + span(13500, chip=1) + span(8100, name="other")
        doc = hotspots(profile(text), zone="BRISC", device=0, limit=1)
        self.assertEqual(doc["groups"], 2)
        self.assertEqual(doc["hotspots"], [dict(device="0", x="2", y="3", risc="BRISC",
                         zone="BRISC-KERNEL", calls=1, us=3, cores=2, median_us=2, ratio=1.5)])

    def test_metrics(self):
        text = span(1350) + span(4050)
        for metric, expected in (("total", 4), ("max", 3), ("mean", 2)):
            self.assertEqual(hotspots(profile(text), metric=metric)["hotspots"][0]["us"], expected)
        self.assertIsNone(hotspots(profile(span(0)))["hotspots"][0]["ratio"])
        self.assertEqual(hotspots(profile(""))["hotspots"], [])
        with self.assertRaises(ValueError):
            hotspots(profile(text), metric="bad")

    def test_clock_and_calls(self):
        a = span(1350) + span(1350)
        b = span(1500)
        row = compare_profiles(profile(a), profile(b, 1000))["changes"][0]
        self.assertEqual((row["a_calls"], row["b_calls"], row["delta_us"], row["pct"]), (2, 1, .5, 50))
        total = compare_profiles(profile(a), profile(b, 1000), metric="total")
        self.assertEqual(total["changes"][0]["pct"], -25)

    def test_coordinates(self):
        a = span(1350) + span(4050, x=2)
        b = span(2700) + span(1350, x=2)
        doc = compare_profiles(profile(a), profile(b), per_core=True, limit=1)
        self.assertEqual(doc["matched"], 2)
        self.assertEqual(doc["changes"][0]["x"], "2")
        self.assertEqual(doc["changes"][0]["delta_us"], -2)
        single = compare_profiles(profile(a), profile(b), core="1,3")
        self.assertEqual(single["changes"][0]["pct"], 100)
        self.assertEqual(compare_profiles(profile(a), profile(b))["changes"][0]["delta_us"], -.5)

    def test_group_churn(self):
        a = span(0) + span(1350, name="removed")
        b = span(1350) + span(1350, name="added")
        doc = compare_profiles(profile(a), profile(b))
        self.assertEqual((doc["matched"], doc["added"], doc["removed"]), (1, 1, 1))
        self.assertIsNone(doc["changes"][0]["pct"])
        for row in doc["changes"][1:]:
            self.assertIsNone(row["delta_us"])
            self.assertIsNone(row["pct"])

    def test_invalid_comparison(self):
        for b in ("", span(1, chip=1), event(3) + span(1)):
            with self.assertRaises(ValueError):
                compare_profiles(profile(span(1)), profile(b))
        for opts in (dict(core="1"), dict(metric="median"), dict(limit=0)):
            with self.assertRaises(ValueError):
                compare_profiles(profile(span(1)), profile(span(1)), **opts)

    def test_cli(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "raw.csv"
            path.write_text(HEADER + span(1350))
            cli = [sys.executable, "-m", "kt_axi", "--json"]
            doc = json.loads(subprocess.check_output(cli + ["tt-hotspots", path]))
            self.assertEqual(doc["hotspots"][0]["us"], 1)
            doc = json.loads(subprocess.check_output(cli + ["tt-compare", path, path, "--per-core"]))
            self.assertEqual(doc["changes"][0]["delta_us"], 0)
