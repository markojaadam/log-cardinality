"""Distinct counting of 64-bit digests: exact up to a limit, then HyperLogLog."""

from __future__ import annotations

import math
from hashlib import blake2b

PRECISION = 14
REGISTERS = 1 << PRECISION
RELATIVE_STD_ERROR = 0.0081

_RANK_BITS = 64 - PRECISION
_RANK_MASK = (1 << _RANK_BITS) - 1
_ALPHA_INF = 1 / (2 * math.log(2))


def _sigma(x: float) -> float:
    """Correction term for empty registers."""
    if x == 1.0:
        return math.inf
    weight = 1.0
    total = x
    while True:
        x *= x
        previous = total
        total += x * weight
        weight += weight
        if total == previous:
            return total


def _tau(x: float) -> float:
    """Correction term for saturated registers."""
    if x == 0.0 or x == 1.0:
        return 0.0
    weight = 1.0
    total = 1 - x
    while True:
        x = math.sqrt(x)
        previous = total
        weight *= 0.5
        total -= (1 - x) ** 2 * weight
        if total == previous:
            return total / 3


def _estimate(registers: bytearray) -> float:
    """Ertl's improved raw estimator (arXiv:1702.01284); needs no empirical bias tables."""
    counts = [registers.count(rank) for rank in range(_RANK_BITS + 2)]
    z = REGISTERS * _tau((REGISTERS - counts[_RANK_BITS + 1]) / REGISTERS)
    for rank in range(_RANK_BITS, 0, -1):
        z = 0.5 * (z + counts[rank])
    z += REGISTERS * _sigma(counts[0] / REGISTERS)
    return _ALPHA_INF * REGISTERS * REGISTERS / z


def digest(tagged: bytes) -> int:
    return int.from_bytes(blake2b(tagged, digest_size=8).digest(), "big")


class DistinctCounter:
    def __init__(self, exact_limit: int) -> None:
        self._limit = exact_limit
        self._exact: set[int] = set()
        self._registers: bytearray | None = None

    @property
    def approximate(self) -> bool:
        return self._registers is not None

    def add(self, value: int) -> None:
        if self._registers is not None:
            self._update(self._registers, value)
            return
        self._exact.add(value)
        if len(self._exact) > self._limit:
            registers = bytearray(REGISTERS)
            for item in self._exact:
                self._update(registers, item)
            self._registers = registers
            self._exact = set()

    @staticmethod
    def _update(registers: bytearray, value: int) -> None:
        index = value >> _RANK_BITS
        rank = _RANK_BITS - (value & _RANK_MASK).bit_length() + 1
        if rank > registers[index]:
            registers[index] = rank

    def count(self) -> int:
        """Exact count, or an estimate that is never at or below the exact limit."""
        if self._registers is None:
            return len(self._exact)
        estimate = _estimate(self._registers)
        # Switching to HyperLogLog proves that more than `limit` distinct digests exist.
        return max(round(estimate), self._limit + 1)
