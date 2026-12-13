"""Keyed random numbers.

Instead of one long random stream, every random draw gets its own small generator
built from (seed, keys...). Example: the delay of the PO ordered on day 37 for P012
always comes from krng(seed, "delay", "P012", 37).

Why: when we re-run the world WITHOUT one planted scenario (to prove what caused a
stop), every unrelated random draw stays the same. Only the scenario's effects change.
"""
import zlib

import numpy as np


def krng(seed: int, *keys) -> np.random.Generator:
    return np.random.default_rng([seed] + [zlib.crc32(str(k).encode()) for k in keys])
