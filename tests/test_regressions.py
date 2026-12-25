import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from kt_axi.api import regressions
from kt_axi.output import compact, load_counter, select_output
from test_hotspots import profile, span


class RegressionTests(unittest.TestCase):
    def test_inclusive_thresholds(self):
        doc = regressions(profile(span(2700)), profile(span(2835)))
        self.assertEqual(doc["flagged"], 1)
        self.assertEqual(doc["regressions"][0]["pct"], 5)
        for a, b in [(2700, 2834), (100, 200), (10000, 10200), (7000, 6900)]:
            self.assertEqual(regressions(profile(span(a)), profile(span(b)))["flagged"], 0)

    def test_scan_before_limit(self):
        a = span(5000) + span(1000, x=2) + span(1000, x=3)
        b = span(1000) + span(1300, x=2) + span(1200, x=3)
        doc = regressions(profile(a), profile(b), per_core=True, limit=1)
        self.assertEqual(doc["flagged"], 2)
        self.assertEqual([r["x"] for r in doc["regressions"]], ["2"])

    def test_coverage(self):
        a = span(0) + span(1350, x=2)*2 + span(1350, x=3) + span(1, x=4)
        b = span(10) + span(2700, x=2)*2 + span(2700, x=3)*2 + span(1, x=5)
        doc = regressions(profile(a), profile(b), per_core=True, metric="total")
        self.assertEqual((doc["eligible"], doc["skipped"], doc["added"], doc["removed"]), (1, 2, 1, 1))
        self.assertEqual(regressions(profile(a), profile(b), per_core=True, min_calls=2)["eligible"], 1)

    def test_clocks_and_peak(self):
        report = regressions(profile(span(1350)), profile(span(1200), 1000), metric="max")
        self.assertEqual(report["regressions"][0]["delta_us"], .2)
        same = regressions(profile(span(1)), profile(span(1)), min_percent=0, min_us=0)
        self.assertEqual(same["flagged"], 0)

    def test_invalid(self):
        for kw in (dict(min_percent=float("nan")), dict(min_us=-1), dict(min_calls=0),
                   dict(min_calls=2), dict(limit=0), dict(min_us=float("inf"))):
            with self.assertRaises(ValueError):
                regressions(profile(span(1)), profile(span(2)), **kw)
        with self.assertRaises(ValueError):
            regressions(profile(span(0)), profile(span(1)))

    def test_exit_codes(self):
        with TemporaryDirectory() as tmp:
            a, b = Path(tmp)/"a", Path(tmp)/"b"
            a.write_text(profile(span(1000)).read())
            cmd = [sys.executable, "-m", "kt_axi", "--json", "tt-regress", a, b]
            for cycles, code in [(1300, 1), (1000, 0), (None, 2)]:
                b.write_text(profile(span(cycles) if cycles else "").read())
                r = subprocess.run(cmd, text=True, capture_output=True)
                self.assertEqual(r.returncode, code, r.stdout)
                self.assertIn("error" if code == 2 else "flagged", json.loads(r.stdout))


class SelectionTests(unittest.TestCase):
    def test_score_and_tie(self):
        doc = dict(data=[dict(x=1), dict(x=2)])
        seen = []
        def count(text):
            seen.append(text)
            return 1 if text.startswith("{") else 2
        fmt, text, n = select_output(doc, count)
        self.assertEqual((fmt, json.loads(text), n), ("json", doc, 1))
        self.assertEqual(len(seen), 5)
        self.assertTrue(all(s.endswith("\n") for s in seen))
        self.assertEqual(select_output(doc, lambda _: 1)[0], "toon")

    def test_shared_preserves_types_and_escapes(self):
        doc = dict(rows=[dict(zone="a b", x=1, note="a\tb"), dict(zone="a b", x="1", note="a\tb")])
        text = compact(doc, "shared")
        self.assertIn('all rows: zone="a b" note="a\\tb"', text)
        self.assertTrue(text.endswith('x\n1\n"1"'))
        self.assertIn('x\n1\n1', compact(dict(rows=[dict(x=1)]*2), "shared"))

    def test_missing_tokenizer(self):
        with self.assertRaises(ValueError):
            load_counter("/no/such/tokenizer.json")
        p = subprocess.run([sys.executable, "-m", "kt_axi", "--json", "--tokenizer", "x", "results"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)
        self.assertIn("error", json.loads(p.stdout))
