"""GF(256) arithmetic: primitive polynomial 0x11d, generator 2.

Elements are ints in ``range(256)``.  Addition/subtraction in GF(2^8) are
both XOR; multiplication/division go through discrete exp/log tables with
respect to the generator 2, which is primitive for 0x11d (its powers cycle
through all 255 non-zero elements).

Pure-Python table lookups: fine for small files / research, not production
storage throughput.
"""

from __future__ import annotations

_POLY = 0x11D
_GENERATOR = 2

# _EXP[i] = generator**i for i in range(255), duplicated to length 512 so
# gf_mul can index _EXP[log_a + log_b] without a modulo.
_EXP = [0] * 512
_LOG = [0] * 256

_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= _POLY
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]
del _x, _i


def _check(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int in range(256), got {value!r}")
    if not 0 <= value <= 255:
        raise ValueError(f"{name} must be in range(256), got {value}")
    return value


def gf_mul(a: int, b: int) -> int:
    """Multiply two GF(256) elements."""
    _check(a, "a")
    _check(b, "b")
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def gf_div(a: int, b: int) -> int:
    """Divide ``a`` by ``b`` in GF(256).  ``b == 0`` -> ZeroDivisionError."""
    _check(a, "a")
    _check(b, "b")
    if b == 0:
        raise ZeroDivisionError("GF(256) division by zero")
    if a == 0:
        return 0
    return _EXP[_LOG[a] - _LOG[b] + 255]


def gf_inv(a: int) -> int:
    """Multiplicative inverse of ``a``.  ``a == 0`` -> ZeroDivisionError."""
    _check(a, "a")
    if a == 0:
        raise ZeroDivisionError("GF(256) inverse of zero")
    return _EXP[255 - _LOG[a]]


def gf_pow(a: int, p: int) -> int:
    """``a`` raised to integer power ``p`` in GF(256).

    ``gf_pow(0, 0) == 1`` by convention (needed for Vandermonde row x=0);
    ``gf_pow(0, negative)`` raises ZeroDivisionError.
    """
    _check(a, "a")
    if isinstance(p, bool) or not isinstance(p, int):
        raise ValueError(f"p must be an int, got {p!r}")
    if p == 0:
        return 1
    if a == 0:
        if p < 0:
            raise ZeroDivisionError("GF(256) inverse of zero")
        return 0
    return _EXP[(_LOG[a] * p) % 255]


__all__ = ["gf_mul", "gf_div", "gf_inv", "gf_pow"]
