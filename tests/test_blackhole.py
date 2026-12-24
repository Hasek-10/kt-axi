import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from kt_axi.api import results, zones
from kt_axi.ledger import Ledger
from kt_axi.output import compact

HEADER = ("ARCH: blackhole, CHIP_FREQ[MHz]: 1350, Max Compute Cores: 120\n"
          "PCIe slot, core_x, core_y, RISC processor type, timer_id, time[cycles since reset], "
          "data, run host ID, trace id, trace id counter, zone name, type, source line, source file, meta data\n")


def event(tick, kind="START", chip=0, x=1, host=42, name="BRISC-KERNEL"):
    return f'{chip},{x},3,BRISC,52,{tick},0,{host},,,{name},ZONE_{kind},4,"a,b.cc",\n'


class Blackhole(unittest.TestCase):
    def test_nested_and_interleaved(self):
        text = (HEADER + event(1) + event(2, x=2) + event(100) + event(500, "END")
                + event(1351, "END") + event(2702, "END", x=2))
        doc = zones(io.StringIO(text))
        self.assertEqual(doc["pairs"], 3)
        self.assertEqual(doc["zones"], [dict(device="0", risc="BRISC", zone="BRISC-KERNEL",
                                             calls=3, cycles=4450, mean_us=1.098765, max_us=2.0)])

    def test_empty(self):
        self.assertEqual(zones(io.StringIO(HEADER))["events"], 0)

    def test_unmatched(self):
        text = HEADER + event(10) + event(20, "END", host=43) + event(50, "SUM")
        doc = zones(io.StringIO(text))
        self.assertEqual((doc["ignored"], doc["unmatched_starts"], doc["unmatched_ends"]), (1, 1, 1))
        self.assertEqual(doc["zones"], [])

    def test_rank_and_filters(self):
        text = HEADER + event(10) + event(30, "END") + event(2, chip=1) + event(42, "END", chip=1)
        doc = zones(io.StringIO(text), limit=1)
        self.assertEqual((doc["groups"], doc["zones"][0]["device"]), (2, "1"))
        self.assertEqual(zones(io.StringIO(text), device=0, zone="BRISC", risc="BRISC")["pairs"], 1)
        self.assertEqual(zones(io.StringIO(text), risc="NCRISC")["pairs"], 0)

    def test_invalid(self):
        for text in ["", HEADER.replace("1350", "0"), HEADER.replace("blackhole", "other"),
                     HEADER + "0,1\n", HEADER + event(2) + event(1, "END"), HEADER + event("bad")]:
            with self.assertRaises(ValueError):
                zones(io.StringIO(text))

    def test_cli(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile.csv"
            path.write_text(HEADER + event(0) + event(1350, "END"), encoding="utf-8-sig")
            output = subprocess.check_output([sys.executable, "-m", "kt_axi", "--json", "tt-zones", path])
            self.assertEqual(json.loads(output)["zones"][0]["mean_us"], 1)


class Pages(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Ledger(tmp.name)

    def add(self, name):
        self.db.append("runs", dict(run=name, failed=False, rc=0,
                                    results=[dict(part=p) for p in ("x", "y", "z")]))

    def test_cross_run(self):
        self.add("a")
        self.add("b")
        token = "start"
        seen = []
        for more in (True, True, False):
            doc = results(self.db, cursor=token, limit=2)
            self.assertEqual(doc["more"], more)
            seen.extend(doc["results"])
            token = doc["cursor"]
        self.assertEqual(seen, results(self.db)["results"])
        self.assertEqual(results(self.db, cursor=token)["cursor"], token)

    def test_tail_and_append(self):
        self.assertEqual(results(self.db, cursor="tail")["cursor"], "start")
        self.add("a")
        token = results(self.db, cursor="tail", part="z")["cursor"]
        self.add("b")
        doc = results(self.db, cursor=token, part="z", fields=["run"])
        self.assertEqual(doc["results"], [{"run": "b"}])
        for mode in ("toon", "auto", "tsv"):
            self.assertIn(doc["cursor"], compact(doc, mode))

    def test_bad_cursor(self):
        self.add("a")
        token = results(self.db, cursor="tail")["cursor"]
        for options in (dict(part="z"), dict(after="a"), dict(count_only=True), dict(group_by="eq")):
            with self.assertRaises(ValueError):
                results(self.db, cursor=token, **options)
        (self.db.home / "runs.jsonl").write_text("")
        for cursor in (token, "bogus"):
            with self.assertRaises(ValueError):
                results(self.db, cursor=cursor)

    def test_sparse_and_empty_run(self):
        self.db.append("runs", dict(run="bad", failed=True, rc=1, results=[]))
        self.add("a")
        doc = results(self.db, cursor="start", failed=True, fields=["part", "run"])
        self.assertEqual(doc["results"], [dict(part=None, run="bad")])
        self.assertFalse(doc["more"])
