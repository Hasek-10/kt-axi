import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from kt_axi.api import (
    decode,
    history,
    record,
    Ledger,
    optimize,
    resident_runs,
    hotspots,
    zones,
)
from kt_axi.cli import parser, execute
from kt_axi.profile_cache import CachedProfile
from test_blackhole import HEADER, event
from test_trace import fork


def run_pair():
    base = dict(
        run="g",
        fixture="example",
        workload="example",
        build="hash",
        hardware="bh4",
        config="cfg",
        model="model",
        trial="1",
        kernel="gdn",
        width=1,
        tokens=6,
        elapsed_us=6000,
        groups=0,
        accepted=0,
        output="abc",
        reference="abc",
    )
    return base, dict(
        base,
        run="r",
        width=3,
        groups=3,
        accepted=3,
        prefixes=[0, 2, 1],
        elapsed_us=5400,
        cycle_us=1500,
    )


class Analysis(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "input"
        self.g = fork()
        self.g["committed"] = 2
        self.g["spans"][1]["chip"] = "1"
        self.path.write_text(json.dumps(self.g))
        self.db = Ledger(self.root)
        self.a, self.b = run_pair()

    def test_rates(self):
        r = decode(run_pair(), "efficiency")["measurements"][1]
        self.assertEqual(
            (r["break_even"], r["wasted_rows"], r["cycle_us"]), (0.4, 3, 1500)
        )
        self.assertEqual(decode(run_pair(), "recommend")["measurements"][0]["width"], 3)
        self.assertEqual(
            [x["accepted"] for x in decode(run_pair(), "acceptance")["measurements"]],
            [2, 1],
        )
        c = dict(self.b, run="other", trial="2", elapsed_us=9000)
        d = dict(self.a, run="control", trial="2")
        self.assertEqual(
            decode([self.a, self.b, c, d], "recommend")["measurements"][0]["width"], 1
        )

    def test_guards(self):
        for k, v in (
            ("accepted", 4),
            ("prefixes", [3]),
            ("output", "def"),
            ("config", "other"),
            ("trial", "other"),
            ("elapsed_us", 0),
            ("tokens", 1),
            ("width", 2),
            ("model", "other"),
        ):
            with self.subTest(k=k), self.assertRaises(ValueError):
                decode([self.a, dict(self.b, **{k: v})], "recommend")
        with self.assertRaises(ValueError):
            decode([self.b], "recommend")
        with self.assertRaises(ValueError):
            decode([self.b, self.b])

    def test_archive(self):
        modes = {
            k: dict(
                ctx=1,
                n=11,
                visible=10,
                us=10,
                groups=0 if k == "G" else 6,
                emitted=0 if k == "G" else 9,
                cycle_us=1,
                replay=0.5,
            )
            for k in "G234"
        }

        def data(v):
            return resident_runs(
                {"text1": modes},
                trial="a",
                build="b",
                hardware="h",
                model="m",
                config="c",
                verified=v,
            )

        with self.assertRaises(ValueError):
            decode(data(False))
        self.assertEqual(decode(data(True))["measurements"][3]["tokens"], 9)
        with self.assertRaises(ValueError):
            decode(data(True), "acceptance")

    def test_registry(self):
        record(self.db, self.a)
        record(self.db, self.b)
        record(self.db, dict(self.b, run="bad", trial="2", elapsed_us=1, output="def"))
        with self.assertRaises(ValueError):
            record(self.db, dict(self.a, run="copy"))
        with self.assertRaises(ValueError):
            history(self.db, "compare", query=["g", "r"])
        self.assertEqual(
            history(self.db, "compare", query=["g", "r"], allow=["width"])[
                "tok_s_change_pct"
            ],
            11.1111,
        )
        self.assertEqual(history(self.db, "best")["experiments"][0]["run"], "r")
        self.assertEqual(history(self.db, "rejected", kernel="gdn")["count"], 1)
        self.assertEqual(history(self.db, "similar", build="hash")["count"], 3)
        self.assertEqual(history(self.db, "search", query="GDN")["count"], 3)
        with self.assertRaises(ValueError):
            history(self.db, "compare", query=["r", "bad"])

    def test_simulate(self):
        for stage, delta in (("send", 1), ("math", 0), ("remote", 0.4)):
            row = optimize(self.path, "simulate", stage=stage, faster=20)["analysis"][0]
            self.assertEqual(row["saved_us"], delta)
        self.assertEqual(optimize(self.path, "bottlenecks", by="layer")["matched"], 1)
        self.assertEqual(
            optimize(self.path, "imbalance")["analysis"][0]["sync_wait_lane_us"], 3
        )
        self.g["source"] = "host-bracket-only"
        self.path.write_text(json.dumps(self.g))
        with self.assertRaises(ValueError):
            optimize(self.path)

    def test_join(self):
        paths = []
        for i, tags in enumerate(
            (
                dict(forge_op="x"),
                dict(
                    ttnn_op="y", kernel="z", flops=1e6, dram_bytes=3000, link_bytes=50
                ),
            )
        ):
            p = self.root / str(i)
            p.write_text(
                json.dumps(dict(fixture="fixture", group=2, id="send", **tags))
            )
            paths.append(p)
        r = optimize(self.path, "correlate", annotations=paths)
        self.assertEqual(r["untagged"], 3)
        self.assertIn(
            ("x", "y", "z"),
            [(x["forge_op"], x["ttnn_op"], x["kernel"]) for x in r["analysis"]],
        )
        row = optimize(
            self.path, "roofline", annotations=paths, tflops=1, dram_gbs=1, link_gbs=1
        )["analysis"][0]
        self.assertEqual((row["limiter"], row["headroom_us"]), ("dram", 2))
        with self.assertRaises(ValueError):
            optimize(self.path, "correlate", annotations=paths * 2)
        paths[0].write_text(
            json.dumps(dict(fixture="fixture", group=2, id="unknown", kernel="oops"))
        )
        with self.assertRaises(ValueError):
            optimize(self.path, "correlate", annotations=paths)

    def test_trace_identity(self):
        other = self.root / "other"
        self.g["rows"] = 3
        self.g["fixture"] = self.b["fixture"]
        self.g["experiment"] = self.b
        self.path.write_text(json.dumps(self.g))
        other.write_text(json.dumps(self.g))
        args = parser().parse_args(["trace", "compare", str(self.path), str(other)])
        self.assertIn("matched", execute(args)["parity"])
        self.g["experiment"]["build"] = "different"
        other.write_text(json.dumps(self.g))
        with self.assertRaises(ValueError):
            execute(args)

    def test_cache(self):
        self.path.write_text(HEADER + event(1) + event(5, "END"))

        def query(op):
            with self.path.open() as stream:
                return op(CachedProfile(stream, self.root))

        self.assertEqual(query(zones)["pairs"], 1)
        with patch("kt_axi.blackhole.csv.reader", side_effect=AssertionError):
            self.assertEqual(query(hotspots)["pairs"], 1)
        with self.path.open("a") as f:
            f.write(event(6) + event(9, "END"))
        self.assertEqual(query(zones)["pairs"], 2)

    def test_cli(self):
        def call(*args):
            return execute(parser().parse_args(["--home", str(self.root), *args]))

        self.assertEqual(
            call("optimize", "opportunities", str(self.path))["matched"], 4
        )
        self.path.write_text(json.dumps(self.a))
        self.assertEqual(call("history", "record", str(self.path))["run"], "g")
        self.path.write_text("\n".join(map(json.dumps, run_pair())))
        self.assertEqual(call("decode", "recommend", str(self.path))["count"], 1)
