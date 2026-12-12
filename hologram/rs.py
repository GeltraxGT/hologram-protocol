"""Systematic Reed-Solomon-style erasure code over GF(256).

Construction (documented choice): start from the n x k Vandermonde matrix
``V[i][j] = x_i**j`` with distinct evaluation points ``x_i = i`` for
``i in range(n)`` (valid since n <= 255 < 256, so the points are distinct
field elements; x=0 gives the row ``[1, 0, 0, ...]`` via ``0**0 == 1``).
Any k rows of V form a square Vandermonde matrix with distinct points, so
they are invertible.  To make the code *systematic* we right-multiply by
the inverse of the top k x k block: ``E = V @ V_top**-1``.  The top k rows
of E are then the identity, so shards ``0..k-1`` are the zero-padded data
chunks verbatim, and any k rows of E stay invertible (product of two
invertible matrices), which is exactly the any-k-of-n property.

Decoding picks k available shard indices, inverts the corresponding k x k
submatrix of E over GF(256) (Gauss-Jordan), and applies the inverse to the
shard payloads.

Speed note: payload combination uses per-coefficient 256-byte translation
tables plus big-int XOR, which is much faster than a per-byte Python loop,
but this is still pure Python -- small files / research, not production.
"""

from __future__ import annotations

from .gf import gf_inv, gf_mul, gf_pow

# Lazily built translation tables: _MUL_TABLES[c][b] == gf_mul(c, b).
_MUL_TABLES: dict[int, bytes] = {}


def _mul_table(coeff: int) -> bytes:
    table = _MUL_TABLES.get(coeff)
    if table is None:
        table = bytes(gf_mul(coeff, b) for b in range(256))
        _MUL_TABLES[coeff] = table
    return table


def _combine(coeffs: list[int], chunks: list[bytes], length: int) -> bytes:
    """Return sum_i coeffs[i] * chunks[i] byte-wise over GF(256)."""
    acc = 0
    for coeff, chunk in zip(coeffs, chunks):
        if coeff == 0:
            continue
        if coeff == 1:
            acc ^= int.from_bytes(chunk, "big")
        else:
            acc ^= int.from_bytes(chunk.translate(_mul_table(coeff)), "big")
    return acc.to_bytes(length, "big")


def _invert_matrix(matrix: list[list[int]]) -> list[list[int]]:
    """Invert a square matrix over GF(256) via Gauss-Jordan elimination."""
    size = len(matrix)
    # Augment with the identity.
    rows = [
        list(matrix[i]) + [1 if j == i else 0 for j in range(size)]
        for i in range(size)
    ]
    for col in range(size):
        pivot = None
        for r in range(col, size):
            if rows[r][col] != 0:
                pivot = r
                break
        if pivot is None:
            raise ValueError("matrix is singular over GF(256)")
        if pivot != col:
            rows[col], rows[pivot] = rows[pivot], rows[col]
        inv_pivot = gf_inv(rows[col][col])
        if inv_pivot != 1:
            rows[col] = [gf_mul(v, inv_pivot) for v in rows[col]]
        pivot_row = rows[col]
        for r in range(size):
            if r != col and rows[r][col] != 0:
                factor = rows[r][col]
                rows[r] = [
                    v ^ gf_mul(factor, pv) for v, pv in zip(rows[r], pivot_row)
                ]
    return [row[size:] for row in rows]


def _mat_mul(a: list[list[int]], b: list[list[int]]) -> list[list[int]]:
    """Matrix product over GF(256); a is m x k, b is k x k."""
    k = len(b)
    out: list[list[int]] = []
    for row in a:
        out_row = []
        for j in range(k):
            acc = 0
            for t in range(k):
                if row[t] and b[t][j]:
                    acc ^= gf_mul(row[t], b[t][j])
            out_row.append(acc)
        out.append(out_row)
    return out


class ReedSolomon:
    """Systematic (k, n) erasure code: any k of n shards rebuild the data."""

    def __init__(self, k: int, n: int) -> None:
        if (
            isinstance(k, bool)
            or isinstance(n, bool)
            or not isinstance(k, int)
            or not isinstance(n, int)
            or not 1 <= k <= n <= 255
        ):
            raise ValueError(f"require 1 <= k <= n <= 255, got k={k!r}, n={n!r}")
        self.k = k
        self.n = n
        # Vandermonde V[i][j] = i**j, made systematic: E = V @ V_top**-1.
        vandermonde = [[gf_pow(i, j) for j in range(k)] for i in range(n)]
        if k == 1:
            # V is a column of 1s (i**0 == 1); already systematic.
            self._matrix = vandermonde
        else:
            top_inv = _invert_matrix(vandermonde[:k])
            self._matrix = _mat_mul(vandermonde, top_inv)

    def shard_len(self, data_len: int) -> int:
        """Bytes per shard for ``data_len`` bytes of input: ceil(len/k), min 1."""
        if isinstance(data_len, bool) or not isinstance(data_len, int) or data_len < 0:
            raise ValueError(f"data_len must be a non-negative int, got {data_len!r}")
        return max(1, -(-data_len // self.k))

    def encode(self, data: bytes) -> list[bytes]:
        """Encode ``data`` into n shards; shards[0:k] are padded data chunks."""
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise ValueError(f"data must be bytes-like, got {type(data).__name__}")
        data = bytes(data)
        length = self.shard_len(len(data))
        padded = data + b"\x00" * (length * self.k - len(data))
        chunks = [padded[i * length : (i + 1) * length] for i in range(self.k)]
        shards = list(chunks)  # systematic part, verbatim
        for i in range(self.k, self.n):
            shards.append(_combine(self._matrix[i], chunks, length))
        return shards

    def decode(self, shards: dict[int, bytes], orig_len: int) -> bytes:
        """Rebuild the original ``orig_len`` bytes from >= k distinct shards.

        Raises ValueError on fewer than k shards, indices outside [0, n),
        or inconsistent shard lengths.
        """
        if isinstance(orig_len, bool) or not isinstance(orig_len, int) or orig_len < 0:
            raise ValueError(f"orig_len must be a non-negative int, got {orig_len!r}")
        if not isinstance(shards, dict):
            raise ValueError("shards must be a dict[int, bytes]")
        for index in shards:
            if (
                isinstance(index, bool)
                or not isinstance(index, int)
                or not 0 <= index < self.n
            ):
                raise ValueError(f"shard index out of range [0, {self.n}): {index!r}")
        if len(shards) < self.k:
            raise ValueError(
                f"need at least k={self.k} distinct shards, got {len(shards)}"
            )
        expected = self.shard_len(orig_len)
        normalised: dict[int, bytes] = {}
        for index, payload in shards.items():
            if not isinstance(payload, (bytes, bytearray, memoryview)):
                raise ValueError(f"shard {index} payload must be bytes-like")
            payload = bytes(payload)
            if len(payload) != expected:
                raise ValueError(
                    f"inconsistent shard length for index {index}: "
                    f"{len(payload)} != expected {expected}"
                )
            normalised[index] = payload

        chosen = sorted(normalised)[: self.k]
        if chosen == list(range(self.k)):
            chunks = [normalised[i] for i in chosen]
        else:
            submatrix = [self._matrix[i] for i in chosen]
            inverse = _invert_matrix(submatrix)
            selected = [normalised[i] for i in chosen]
            chunks = [
                _combine(inverse[row], selected, expected) for row in range(self.k)
            ]
        return b"".join(chunks)[:orig_len]


__all__ = ["ReedSolomon"]
