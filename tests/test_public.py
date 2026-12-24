import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from kt_axi.logs import digest, parse_line
from kt_axi.ledger import Ledger
from kt_axi.paired import compare_pairs


class Timing(unittest.TestCase):
    def test_effects(self):
        for b, verdict in ((98, "B faster"), (103, "B slower"), (100, "no difference")):
            self.assertEqual(compare_pairs([(100, b)]*5, .5)["verdict"], verdict)
        pairs = [(100, x) for x in (96, 102, 101, 99, 100)]
        self.assertEqual(compare_pairs(pairs, .5)["verdict"], "inconclusive")
        self.assertEqual(compare_pairs(pairs, .5), compare_pairs(pairs, .5))

    def test_invalid_measurements(self):
        for b in (math.nan, math.inf, None, -1, 0, True):
            with self.assertRaises(ValueError):
                compare_pairs([(1, b)]*5, .5)
        with self.assertRaises(ValueError):
            compare_pairs([(1, 2)]*4, .5)

    def test_digest(self):
        summary = digest(iter(["noise", "FAIL wrong result"] + ["KT part=x"]*500), limit=3)
        self.assertEqual(summary["selected"][0][0], 2)
        self.assertEqual(len(summary["selected"]), 3)
        self.assertEqual(digest(["PASS", "WATCHDOG"], "PASS")["matches"], 1)

    def test_parser(self):
        self.assertEqual(parse_line('KT part=foo us=4 note="two words" eq=no')["note"], "two words")
        for line in ("KT part=x eq=unknown", "KT part=x us=nan", "KT part=x us=2 us=3", "KT rows=1"):
            with self.assertRaises(ValueError):
                parse_line(line)


class CLI(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.db = Ledger(self.home)

    def cli(self, *args, rc=0):
        p = subprocess.run([sys.executable, "-m", "kt_axi", "--home", self.home, "--json", *args],
                           capture_output=True, text=True, timeout=6)
        self.assertEqual(p.returncode, rc, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def test_run(self):
        result = self.cli("run", "ok", "--", sys.executable, "-c", "print('KT part=p us=1 eq=yes')")
        self.assertFalse(result["failed"])
        self.cli("run", "ok", "--", "false", rc=2)
        self.cli("run", "../oops", "--", "false", rc=2)
        self.cli("run", "bad", "--", sys.executable, "-c", "print('FAIL');exit(1)", rc=1)
        self.assertEqual(self.cli("results", "--failed")["count"], 1)
        self.assertEqual(self.cli("log", self.home / "bad.out")["failures"], 1)

    def test_timeout(self):
        result = self.cli("run", "--timeout", "1", "slow", "--", sys.executable, "-c",
                          "import time;time.sleep(10)", rc=1)
        self.assertEqual(result["rc"], 124)

    def generate(self, last="eq=yes"):
        pairs = []
        for i in range(5):
            pair = [f"a{i}", f"b{i}"]
            pairs.append(pair)
            for j, name in enumerate(pair):
                eq = last if name=="b4" else "eq=yes"
                path = self.home / name
                path.write_text(f"KT part=p us={50-j} fixture=hello output=abc rows=2 {eq}\n")
                self.db.ingest(name, path)
        plan = self.home / "plan.json"
        plan.write_text(json.dumps(dict(pairs=pairs, metric="us", part="p", min_percent=.5)))
        return plan

    def test_comparison(self):
        plan = self.generate()
        self.assertEqual(self.cli("ab", plan)["verdict"], "B faster")
        self.assertIn("already recorded", self.cli("ab", plan, rc=2)["error"])

    def test_failed(self):
        self.cli("ab", self.generate("eq=no"), rc=2)

    def test_mismatch(self):
        self.cli("ab", self.generate("eq=yes ctx=23"), rc=2)

    def test_missing_correctness(self):
        self.cli("ab", self.generate(""), rc=2)

    def test_tt_lab(self):
        path = self.home / "profile"
        text = ("0 command 0.03 s, next token 42\n"
                "device logits exact match: 1 tokens, 123 values each\n"
                "  router      20 cycles/token  4.0%\n  total    500 cycles/token\n")
        path.write_text(text)
        r = self.cli("tt-lab", "checked", path, "--fixture", "abc")["results"][0]
        self.assertEqual(r["cycles"], 500)
        self.assertNotIn("us", r)
        path.write_text(text.replace("exact match", "differ"))
        self.cli("tt-lab", "mismatch", path, "--fixture", "abc", rc=2)
        path.write_text(text + text)
        self.cli("tt-lab", "duplicate", path, "--fixture", "abc", rc=2)

    def test_experiment(self):
        def command(us):
            return json.dumps(["echo", f"KT part=p us={us} fixture=f output=g eq=yes"])
        result = self.cli("experiment", "demo", "--a", command(12), "--b", command(10),
                          "--part", "p", "--min-percent", "0.5")
        self.assertEqual(result["pairs"], 5)
        self.assertEqual(result["verdict"], "B faster")
        self.assertEqual([row["run"][-2:] for row in self.db.records()],
                         "a0 b0 a1 b1 b2 a2 a3 b3 b4 a4 a5 b5".split())

    def test_fields(self):
        self.generate()
        self.assertEqual(self.cli("results", "--fields", "part,us", "--run", "a1")["results"],
                         [{"part": "p", "us": 50}])
        self.cli("results", "--fields", "unknown", rc=2)
        self.cli("results", "--lim", "10", rc=2)

    def test_toon(self):
        self.generate()
        args = [sys.executable, "-m", "kt_axi", "--home", self.home, "results", "--fields", "part,us"]
        self.assertIn("results[8]{part,us}", subprocess.check_output(args, text=True))
        self.assertEqual(subprocess.check_output([*args, "--run", "b1"], text=True), "part: p\nus: 49.0\n")

    def test_timing_annotation(self):
        row = parse_line("KT part=round_time mode=host (runner's note)")
        self.assertEqual(row["note"], "(runner's note)")
