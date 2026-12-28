from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from kt_axi.api import (
    DispatchRecorder,
    forecast,
    memory_pressure,
    policies,
    Ledger,
    history,
    record,
    decode,
    optimize,
)
from kt_axi.cli import parser, execute
from test_analysis import run_pair
from test_blackhole import HEADER, event


def fixture():
    lines = []
    for arm in "GB4RS":
        g = 0 if arm == "G" else 3
        w = 1 if not g else 3
        tag = "story1 " + arm
        lines.extend(
            [
                f"PARITY {tag} " + "a" * 64,
                f"KT part=adaptive fixture=story1 arm={arm} ctx=5 visible=7 n=7 groups={g} emitted={2*g} us={600 if arm=='4' else 800} ttft_ms={2 if arm=='4' else 1} cycle_us=150 finish=length eq=yes",
                f"SELECT {tag} {w} {g}",
            ]
        )
        if g:
            lines.extend([f"PROOFS {tag} " + "b" * 64, f"DEPTH {tag} 3 2 1 0 0 0 0"])
    return "\n".join(lines)


class RC3(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.f = self.d / "trial.metrics"
        self.f.write_text(fixture())

    def test_policy(self):
        r = policies([self.f], "recommend")["measurements"][0]
        self.assertEqual(
            (r["history_rows"], r["width"], r["second_given_first"]), ("4", 3, 0.5)
        )
        self.assertAlmostEqual(r["noncycle_ms"], 0.15)
        out = execute(
            parser().parse_args(
                ["decode", "recommend", str(self.f), "--objective", "request-latency"]
            )
        )
        self.assertEqual(out["measurements"][0]["arm"], "G")
        self.assertEqual(
            policies([self.f], "history-depth", width=3)["measurements"][0]["width"], 3
        )

    def test_alignment_and_pressure(self):
        self.f.write_text(
            fixture().replace("PARITY story1 4", "ALIGN 4 51.25\nPARITY story1 4")
        )
        rows = policies([self.f])["measurements"]
        self.assertEqual(next(x for x in rows if x["arm"] == "4")["history_ms"], 0.0512)
        plans = {
            "trial": {
                a: [
                    dict(
                        chip="0",
                        pool="L1",
                        core="1",
                        start=0,
                        end=1,
                        capacity=10,
                        bytes=11 if a == "4" else 4,
                        id="x",
                    )
                ]
                for a in "GB4RS"
            }
        }
        self.assertEqual(
            policies([self.f], "recommend", memory_plans=plans)["measurements"][0][
                "arm"
            ],
            "G",
        )

    def test_bad_policy(self):
        for a, b in [
            ("SELECT story1 4 3", "SELECT story1 4 4"),
            ("3 2 1 0", "3 1 2 0"),
            ("PARITY story1 B a", "PARITY story1 B c"),
            ("eq=yes", "eq=no"),
        ]:
            self.f.write_text(fixture().replace(a, b))
            with self.assertRaises(ValueError):
                policies([self.f])

    def test_conditional(self):
        self.assertEqual(
            decode(run_pair(), "acceptance", conditional=True)["measurements"][1][
                "rate"
            ],
            0.5,
        )

    def test_memory(self):
        x = dict(
            id="x",
            pool="L1",
            chip="0",
            core="2,1",
            capacity=835584,
            bytes=843776,
            start=0,
            end=2,
        )
        self.assertEqual(memory_pressure([x])["memory"][0]["excess"], 8192)
        x.update(bytes=500000, offset=0)
        self.assertEqual(
            memory_pressure([x, dict(x, id="y", start=2, end=4)])["failed"], 0
        )
        self.assertEqual(
            memory_pressure([x, dict(x, id="y", bytes=1)])["memory"][0]["status"],
            "overlap",
        )
        self.assertEqual(memory_pressure([x, dict(x, core="3,1")])["spaces"], 2)

    def test_forecast(self):
        data = [
            dict(
                context="test",
                scheduler="pin",
                request_index=1,
                baseline_run=f"a{i}",
                candidate_run=f"b{i}",
                observed_us=9,
                predicted_us=10,
            )
            for i in range(9)
        ]

        def check(n=10):
            return forecast(n, data, context="test", scheduler="pin", cold=False)

        self.assertEqual(check()["decision"], "faster")
        self.assertEqual(check()["low_us"], 9)
        self.assertEqual(check(0.1)["decision"], "abstain")
        data[0]["request_index"] = 0
        self.assertEqual(check()["excluded"], 1)
        self.assertEqual(check()["decision"], "abstain")
        data.append(data[-1])
        with self.assertRaises(ValueError):
            check()

    def test_index(self):
        db = Ledger(self.d)
        a, b = run_pair()
        record(db, a)
        self.assertEqual(history(db, "index")["added"], 1)
        self.assertEqual(history(db, "index")["added"], 0)
        record(db, b)
        self.assertEqual(history(db, "index")["added"], 1)
        self.assertEqual(history(db, "search", limit=1)["count"], 2)
        (self.d / "experiments.jsonl").write_text("")
        self.assertEqual(history(db, "index")["records"], 0)

    def test_dispatch(self):
        c = dict(
            artifact="m", op_id="17", forge_op="ttir.transpose", ttnn_op="ttnn.permute"
        )
        recorder = DispatchRecorder("trial", "inference", [c])
        hooks = {}

        @contextmanager
        def hook(key, fn):
            hooks[key] = fn
            try:
                yield
            finally:
                del hooks[key]

        module = SimpleNamespace(
            register_pre_operation_hook=lambda fn: hook("pre", fn),
            register_post_operation_hook=lambda fn: hook("post", fn),
        )
        op = SimpleNamespace(python_fully_qualified_name=c["ttnn_op"])
        with recorder.ttnn_hooks(module, lambda *args: ("m", "17")) as notify:
            hooks["pre"](op, (), {})
            notify(chip=0, host_id=42)
            hooks["post"](op, (), {}, None)
        self.assertFalse(hooks)
        dispatch = self.d / "dispatch"
        self.assertEqual(recorder.export(dispatch), 1)
        compiler = self.d / "compiler"
        compiler.write_text(json.dumps(c))
        self.f.write_text(HEADER + event(1) + event(11, "END"))
        trace = self.d / "trace"
        execute(
            parser().parse_args(
                [
                    "trace",
                    "capture",
                    str(self.f),
                    "--input",
                    "blackhole",
                    "--fixture",
                    "f",
                    "--rows",
                    "1",
                    "--run-id",
                    "trial",
                    "-o",
                    str(trace),
                ]
            )
        )
        self.assertEqual(
            optimize(trace, "correlate", compiler=compiler, dispatch=dispatch)[
                "linked_spans"
            ],
            1,
        )

    def test_incomplete(self):
        r = DispatchRecorder(
            "trial", "runtime", [dict(artifact="a", op_id="b", ttnn_op="c")]
        )
        with self.assertRaises(ValueError):
            with r.operation("a", "b", "c"):
                pass
        with self.assertRaises(ValueError):
            r.export(self.d / "bad")
