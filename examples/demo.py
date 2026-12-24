"""Synthetic demonstration. Run from the project root, no device required."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    cli = [sys.executable, "-m", "kt_axi", "--home", str(root)]
    pairs = [[f"a{i}", f"b{i}"] for i in range(5)]
    plan = root / "plan.json"
    plan.write_text(json.dumps(dict(pairs=pairs, part="replay", metric="us", min_percent=.5)))
    for i, pair in enumerate(pairs):
        for name in (pair if i % 2 == 0 else reversed(pair)):
            us = (100 if name.startswith("a") else 98) + i
            log = root / (name + ".out")
            log.write_text(f"KT part=replay us={us} rows=4 eq=yes fixture=demo output=abc\n")
            subprocess.run([*cli, "ingest", name, log], check=True, stdout=subprocess.DEVNULL)
    subprocess.run([*cli, "ab", plan], check=True)
