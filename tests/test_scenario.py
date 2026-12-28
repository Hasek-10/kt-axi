import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from kt_axi.api import optimize, lowering, check_direction
from kt_axi.cli import parser, execute
from test_trace import fork
from test_blackhole import HEADER, event


class Replay(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.trace = self.write("trace", fork())

    def write(self, name, *rows):
        p = self.d / name
        p.write_text("".join(json.dumps(r) + "\n" for r in rows))
        return p

    def run_model(self, *rules):
        return optimize(self.trace, "scenario", changes=list(rules))

    def test_joint_wait(self):
        a = dict(stage="send", cut_pct=80)
        b = dict(stage="math", duration_us=2)
        self.assertEqual(self.run_model(a)["saved_us"], 1)
        self.assertEqual(self.run_model(b)["saved_us"], 0)
        self.assertEqual(self.run_model(a, b)["saved_us"], 3)
        self.assertEqual(
            self.run_model(dict(stage="send", cut_pct=-20))["saved_us"], -1
        )
        self.assertEqual(self.run_model(dict(stage="out", gap_us=0))["saved_us"], 1)

    def test_bounds(self):
        for change in [
            dict(cut_pct=101),
            dict(gap_us=-1),
            dict(duration_us=1, cut_pct=1),
            dict(duration_us=float("nan")),
            dict(core="absent", gap_us=0),
            dict(foo=1),
        ]:
            with self.assertRaises(ValueError):
                self.run_model(dict(stage="send", **change))
        with self.assertRaises(ValueError):
            self.run_model(*[dict(stage="send", cut_pct=2)] * 2)

    def test_signs(self):
        for samples, label in [
            ([-2, 1], "mixed_or_zero"),
            ([-2, -1], "contradicted"),
            ([1, 2], "consistent_direction"),
        ]:
            self.assertEqual(check_direction(2, samples)["direction_check"], label)
        with self.assertRaises(ValueError):
            check_direction(1, [1])
        changes = self.write("changes", [dict(stage="send", duration_us=3)])
        report = execute(
            parser().parse_args(
                [
                    "optimize",
                    "scenario",
                    str(self.trace),
                    "--changes",
                    str(changes),
                    "--paired-savings-us",
                    "1",
                    "-2",
                ]
            )
        )
        self.assertEqual(report["direction_check"], "mixed_or_zero")

    def test_fusion_and_expansion(self):
        sources = [
            dict(location=str(i), forge_op=k) for i, k in enumerate(["add", "relu"])
        ]
        ops = [
            dict(op_id="a", ttnn_op="fused", locations=["0", "1"]),
            dict(op_id="b", ttnn_op="add", locations=["0"]),
        ]
        r = lowering(sources, ops, "artifact")
        self.assertEqual(r[0]["forge_op"], "add + relu")
        for bad in [ops[1:], ops + ops, [dict(ops[0], locations=["unknown"])]]:
            with self.assertRaises(ValueError):
                lowering(sources, bad, "artifact")

    def test_raw_to_dispatch(self):
        csv = self.d / "raw"
        csv.write_text(
            HEADER + event(1) + event(5, "END") + event(10, x=2) + event(14, "END", x=2)
        )
        out = self.d / "converted"
        execute(
            parser().parse_args(
                [
                    "trace",
                    "capture",
                    str(csv),
                    "--input",
                    "blackhole",
                    "--rows",
                    "1",
                    "--fixture",
                    "f",
                    "--run-id",
                    "r",
                    "--zone-prefix",
                    "BRISC",
                    "-o",
                    str(out),
                ]
            )
        )
        mapping = self.write(
            "compiler",
            dict(artifact="hash", op_id="0", ttnn_op="linear", forge_op="matmul"),
        )
        d = dict(
            run="r",
            artifact="hash",
            op_id="0",
            runtime="decoder",
            ttnn_op="linear",
            chip="0",
            host_id="42",
            trace_id="-",
            replay_id="-",
        )

        def query(*rows):
            return optimize(
                out,
                "correlate",
                compiler=mapping,
                dispatch=self.write("dispatch", *rows),
            )

        doc = query(d)
        self.assertEqual(doc["linked_spans"], 2)
        self.assertEqual(doc["analysis"][0]["kernel"], "a,b.cc")
        for k in (
            "run",
            "artifact",
            "op_id",
            "chip",
            "host_id",
            "ttnn_op",
            "trace_id",
            "replay_id",
        ):
            with self.subTest(key=k), self.assertRaises(ValueError):
                query(dict(d, **{k: "bad"}))
        with self.assertRaises(ValueError):
            query(d, d)
        with self.assertRaises(ValueError):
            query(d, dict(d, host_id="43"))
