from itertools import combinations
import unittest

from kt_axi.api import forecast
from kt_axi.cli import execute, parser
from kt_axi.scenario import _joint_rank


class JointForecast(unittest.TestCase):
    def test_rank_by_exhaustive_interleaving(self):
        # Enumerate all placements of future observations among the scores.
        for n in range(2, 10):
            for m in range(1, 5):
                ranks = []
                for held in combinations(range(n + m), m):
                    ranks.append(sum(k not in held for k in range(max(held))) + 1)
                ranks.sort()
                for percent in (25, 50, 75, 90, 95):
                    expected = ranks[(percent * len(ranks) - 1) // 100]
                    self.assertEqual(_joint_rank(n, m, percent / 100), expected)

    def test_joint_minimum_and_direction(self):
        ctx = dict(context="add", scheduler="isolated", cold=False)
        rows = [dict(**ctx, baseline_run=f"a{i}", candidate_run=f"b{i}",
                     predicted_us=100, observed_us=100+i) for i in range(54)]
        self.assertEqual(_joint_rank(29, 1, 0.9), 27)
        self.assertEqual(_joint_rank(59, 6, 0.9), 59)
        self.assertEqual(_joint_rank(99, 6, 0.9), 99)
        self.assertEqual(_joint_rank(9, 1, 0.9), 9)
        for m in (0, -1, True, 2.5):
            with self.assertRaises(ValueError):
                forecast(100, rows, horizon=m, **ctx)
        small = forecast(100, rows[:-1], horizon=6, **ctx)
        self.assertEqual(small["decision"], "abstain")
        self.assertNotIn("low_us", small)
        enough = forecast(100, rows, horizon=6, **ctx)
        self.assertEqual((enough["low_us"], enough["high_us"]), (47, 153))
        self.assertEqual(enough["calibration_rank"], 54)
        self.assertEqual(enough["decision"], "faster")
        rows[-1]["observed_us"] = -1
        self.assertEqual(forecast(100, rows, horizon=6, **ctx)["decision"], "abstain")

    def test_cli_underpowered(self):
        args = ["optimize", "scenario", "examples/trace.ndjson", "--changes",
                "examples/changes.json", "--horizon", "6"]
        with self.assertRaises(ValueError):
            execute(parser().parse_args(args))
        report = execute(parser().parse_args(args + ["--calibration",
            "examples/calibration.ndjson", "--context", "toy", "--scheduler",
            "pinned", "--state", "warm"]))
        self.assertEqual(report["horizon"], 6)
        self.assertEqual(report["reason"], "insufficient calibration")
