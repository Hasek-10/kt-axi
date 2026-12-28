"""Alternate two graphs across seven fixed bursts with no sample rejection."""
import time


def collect(sample, order, *, spaced=True, pause=time.sleep, observe=lambda: None):
    raw = {arm: [] for arm in order}
    boundaries = []
    for block in range(7):
        if block and spaced:
            pause(0.1)
            for _ in range(4):
                for arm in order:
                    sample(arm)
        start = observe()
        for index in range(block * 43, (block + 1) * 43):
            for arm in order if index % 2 == 0 else order[::-1]:
                raw[arm].append(sample(arm))
        boundaries.append((start, observe()))
    return raw, boundaries
