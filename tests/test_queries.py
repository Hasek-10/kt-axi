import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from kt_axi.api import ops, results, stages
from kt_axi.ledger import Ledger
from kt_axi.output import compact

CSV = """OP CODE,DEVICE ID,DEVICE KERNEL DURATION [ns],HOST DURATION [ns]
Matmul,0,1500,100
Matmul,1,3000,400
Matmul,0,2500,200
"Add, fused",0,500.5,300
Marker,0,,100
"""
LOG = """next token 42
device logits exact match: 1 tokens
  router      20 cycles/token  4.0%
  total    500 cycles/token
"""


class Profiles(unittest.TestCase):
    def test_rank(self):
        doc = ops(CSV.splitlines(), limit=1)
        self.assertEqual((doc["samples"], doc["skipped"], doc["groups"]), (4, 1, 3))
        self.assertEqual(doc["ops"], [dict(op="Matmul", device="0", calls=2,
                                           total_us=4, mean_us=2, max_us=2.5)])

    def test_filters(self):
        self.assertEqual(ops(CSV.splitlines(), device=1, metric="host")["ops"][0]["mean_us"], .4)
        self.assertEqual(ops(CSV.splitlines(), op="Add")["ops"][0]["total_us"], .5005)
        self.assertEqual(ops(CSV.splitlines(), device=5)["groups"], 0)

    def test_processors(self):
        for key, processor in [("trisc1", "TRISC1"), ("quasar-dm", "QUASAR_DM")]:
            data = CSV.replace("DEVICE KERNEL", f"DEVICE {processor} KERNEL")
            self.assertEqual(ops(data.splitlines(), metric=key)["samples"], 4)

    def test_invalid(self):
        for text in ["bad", CSV + "x,0", CSV + 'x,1,"', CSV + "x,1,-1,0",
                     CSV + "x,1,inf,0", CSV + "x,1,invalid,0", CSV.replace("OP CODE", "DEVICE ID")]:
            with self.assertRaises(ValueError):
                ops(text.splitlines())

    def test_stages(self):
        self.assertEqual(stages(LOG.splitlines())["stages"][0], dict(part="router", cycles=20))
        for text in [LOG + "FAIL", LOG + LOG, LOG + "  total  1 cycles/token", LOG.replace("exact", "bad")]:
            with self.assertRaises(ValueError):
                stages(text.splitlines())

    def test_cli(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile"
            for action, text, key in [("tt-ops", CSV, "ops"), ("tt-stages", LOG, "stages")]:
                path.write_text(text, encoding="utf-8-sig")
                cmd = [sys.executable, "-m", "kt_axi", "--home", path, "--json", action, path]
                self.assertIn(key, json.loads(subprocess.check_output(cmd)))


class Queries(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Ledger(tmp.name)
        for run in ("a", "b", "c"):
            path = self.db.home / run
            path.write_text("KT part=x eq=yes\nKT part=y eq=no\n")
            self.db.ingest(run, path)

    def test_count(self):
        self.assertEqual(results(self.db, after="a", count_only=True, limit=1), {"count": 4})
        self.assertEqual(results(self.db, after="c", count_only=True), {"count": 0})
        self.assertEqual(results(self.db, after="a", run="c", part="x")["count"], 1)
        with self.assertRaises(ValueError):
            results(self.db, after="unknown")

    def test_group(self):
        doc = results(self.db, group_by="eq", limit=1, after="a")
        self.assertEqual(doc, dict(count=4, groups=2, breakdown=[dict(eq=True, count=2)]))
        with self.assertRaises(ValueError):
            results(self.db, group_by="run", count_only=True)

    def test_format(self):
        doc = results(self.db, fields=["part", "eq"])
        self.assertIn("part\teq\nx\ttrue", compact(doc, "tsv"))
        self.assertLess(len(compact(doc, "auto")), len(compact(doc, "toon")))
        self.assertIn('"a\\tb\\nc"', compact(dict(data=[dict(note="a\tb\nc")]), "tsv"))
