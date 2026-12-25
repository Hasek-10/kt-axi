import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from kt_axi.output import compact


class DefaultFormat(unittest.TestCase):
    def test_boundary(self):
        for size in (0, 1, 8, 15, 16, 17, 680):
            doc = dict(count=1000, results=[dict(run="demo", us=i) for i in range(size)])
            expected = "shared" if size >= 16 else "toon"
            self.assertEqual(compact(doc), compact(doc, expected))

    def test_all_equal_and_mixed_types(self):
        rows = [dict(a="two words", b=True, c=None, d=3) for _ in range(16)]
        self.assertEqual(compact(dict(rows=rows)).splitlines(),
                         ["rows[16]:", 'all rows: a="two words" b=true c=null', "d"] + ["3"]*16)
        for i, row in enumerate(rows):
            row["d"] = "3" if i % 2 else 3
            row["b"] = 1 if i % 2 else True
        self.assertIn('all rows: a="two words" c=null\nb d\ntrue 3\n1 "3"', compact(dict(rows=rows)))

    def test_cli_override_and_cursor(self):
        with tempfile.TemporaryDirectory() as home:
            log = Path(home)/"test.log"
            log.write_text("".join(f"KT part=replay us={i} eq=yes\n" for i in range(20)))
            def run(*args):
                return subprocess.check_output(
                    [sys.executable, "-m", "kt_axi", "--home", home, *args], text=True)
            run("ingest", "sample", log)
            args = ["results", "--limit", "16", "--cursor", "start"]
            default = run(*args)
            self.assertIn("all rows: run=sample", default)
            self.assertIn("more: true", default)
            self.assertEqual(default, run("--format", "shared", *args))
            self.assertIn("results[16]{", run("--format", "toon", *args))
            self.assertIn("results[8]{", run("results"))
            page = json.loads(run("--json", *args))
            self.assertEqual(len(page["results"]), 16)
            self.assertIn(page["cursor"], default)
            self.assertIn("results[4]{", run("results", "--cursor", page["cursor"]))
            self.assertIn("selected[20]:", run("log", log, "--limit", "20"))
            self.assertIn("selected[20]{", run("--format", "toon", "log", log, "--limit", "20"))
