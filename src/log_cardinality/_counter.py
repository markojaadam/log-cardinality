"""Distinct counting of 64-bit digests: exact up to a limit, then HyperLogLog."""

from __future__ import annotations

import math
from hashlib import blake2b

PRECISION = 14
REGISTERS = 1 << PRECISION
RELATIVE_STD_ERROR = 0.0081

_RANK_BITS = 64 - PRECISION
_RANK_MASK = (1 << _RANK_BITS) - 1
_ALPHA = 0.7213 / (1 + 1.079 / REGISTERS)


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
        total = math.fsum(math.ldexp(1.0, -rank) for rank in self._registers)
        estimate = _ALPHA * REGISTERS * REGISTERS / total
        zeros = self._registers.count(0)
        if estimate <= 2.5 * REGISTERS and zeros:
            estimate = REGISTERS * math.log(REGISTERS / zeros)
        # Switching to HyperLogLog proves that more than `limit` distinct digests exist.
        return max(round(estimate), self._limit + 1)
