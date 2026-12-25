import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from kt_axi.api import calibrate, profile_sample, significance
from test_hotspots import span, profile


def capture(index, *cycles, per_core=True):
    # Distinct start metadata with identical measured durations.
    text = "".join(span(t, x=x, host=index) for x, t in enumerate(cycles))
    return profile_sample(profile(text), per_core=per_core)


class Inference(unittest.TestCase):
    def setUp(self):
        self.controls = [capture(i, 1350 + i, 1350) for i in range(3)]
        self.pairs = [(capture(100+i, 1350, 1350), capture(200+i, 1620, 1350)) for i in range(10)]

    def test_control_range_and_floors(self):
        items = [capture(i, 1350+i*270, 270000, 1) for i in range(3)]
        doc = calibrate(items)
        self.assertEqual([r["threshold_us"] for r in doc["thresholds"]], [1, .4, .1])
        self.assertEqual(calibrate(items, min_us=3)["thresholds"][0]["threshold_us"], 3)

    def test_holm_and_resolution(self):
        for n, status in [(5, "insufficient_pairs"), (6, "regression")]:
            doc = significance(self.controls, self.pairs[:n], limit=1)
            self.assertEqual(doc["min_pairs"], 6)
            self.assertEqual(doc["status"], status)
            self.assertEqual(doc["tests"][0]["p_holm"], 2/2**n)
            self.assertEqual(doc["significant"], int(n == 6))

    def test_non_unanimous_and_monotone(self):
        pairs = [(capture(10+i, 1350, 1350), capture(30+i, 1620 if i else 1350, 1620))
                 for i in range(10)]
        doc = significance(self.controls, pairs)
        self.assertEqual([r["p_holm"] for r in doc["tests"]], [2/1024, 11/1024])
        self.assertEqual(doc["significant"], 2)
        tied = [(a, capture(60+i, 1620, 1620)) for i, (a,b) in enumerate(pairs)]
        self.assertEqual([r["p_holm"] for r in significance(self.controls, tied)["tests"]], [2/1024]*2)

    def test_ties_and_negative(self):
        pairs = [(a, capture(40+i, 1485, 1200)) for i,(a,b) in enumerate(self.pairs)]
        doc = significance(self.controls, pairs)
        self.assertEqual(doc["status"], "not_detected")
        self.assertEqual([r["above"] for r in doc["tests"]], [0, 0])

    def test_incomplete_family(self):
        pairs = self.pairs[:4] + [(capture(600, 1350), capture(601, 1620))]
        doc = significance(self.controls, pairs)
        self.assertEqual((doc["tested"], doc["incomplete"]), (1, 1))
        self.assertEqual(doc["tests"][0]["p_holm"], 2/32)

    def test_invalid_design(self):
        for controls, pairs in [(self.controls[:2], self.pairs),
                                (self.controls*2, self.pairs),
                                (self.controls, []),
                                (self.controls, self.pairs*2),
                                (self.controls, [(self.controls[0], capture(10, 1400))]),
                                (self.controls, [(capture(11, 1400, per_core=False), capture(12, 1400))])]:
            with self.assertRaises(ValueError):
                significance(controls, pairs)
        for options in [dict(alpha=0), dict(alpha=1), dict(min_us=float("nan")),
                        dict(min_percent=-1), dict(min_calls=2), dict(limit=0)]:
            with self.assertRaises(ValueError):
                significance(self.controls, self.pairs, **options)
        with self.assertRaises(ValueError):
            profile_sample(profile(""))

    def test_plan_cli(self):
        with TemporaryDirectory() as home:
            d = Path(home)
            def write(i, us):
                (d/str(i)).write_text(profile(span(us*1350, host=i)).read())
                return str(i)
            controls = [write(i, 1) for i in range(3)]
            pairs = [[write(10+i, 1), write(20+i, 2)] for i in range(5)]
            plan = d/"plan.json"
            for command, data, code in [("tt-calibrate", pairs, 0),
                                        ("tt-significance", pairs, 1),
                                        ("tt-significance", pairs[:1], 3),
                                        ("tt-significance", [p[::-1] for p in pairs], 0),
                                        ("tt-significance", pairs*2, 2)]:
                plan.write_text(json.dumps(dict(controls=controls, pairs=data)))
                proc = subprocess.run([sys.executable, "-m", "kt_axi", "--json", command, plan],
                                      capture_output=True, text=True)
                self.assertEqual(proc.returncode, code, proc.stdout+proc.stderr)
                self.assertIn("error" if code == 2 else "calibrated", json.loads(proc.stdout))
