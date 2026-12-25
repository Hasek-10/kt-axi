"""Summary conventions for the three standalone benchmark runners."""
import csv
import math
import statistics
import sys


def stats(values):
    return dict(
        n=len(values),
        median=round(statistics.median(values), 4),
        p95=round(sorted(values)[math.ceil(0.95 * len(values)) - 1], 4),
        low=round(min(values), 4),
        high=round(max(values), 4),
    )


def write(rows, stream=None):
    writer = csv.DictWriter(
        stream or sys.stdout, fieldnames=rows[0], lineterminator="\n"
    )
    writer.writeheader()
    writer.writerows(rows)
