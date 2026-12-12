"""Shard dataclass and wire format.

Wire format (CONTRACT.md, binding)::

    HOLO magic | u8 version=1 | u8 index | u8 k | u8 n | u32be orig_len |
    u32be payload_len | 16B content_id | payload | 4B CRC32

The CRC32 (zlib.crc32) covers everything before it and is stored big-endian.
Parsing rejects truncation, trailing bytes, bad magic/version and CRC
mismatch -- all as ValueError, so corruption is detected at parse time and
never silently decoded.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass

MAGIC = b"HOLO"
VERSION = 1
_HEADER = struct.Struct(">4sBBBBII16s")  # magic, ver, index, k, n, orig, plen, cid
HEADER_LEN = _HEADER.size  # 32
CRC_LEN = 4
CONTENT_ID_LEN = 16
_U32_MAX = 0xFFFFFFFF


@dataclass(frozen=True)
class Shard:
    index: int
    k: int
    n: int
    orig_len: int
    content_id: bytes  # 16 bytes: sha256(content)[:16]
    payload: bytes

    def __post_init__(self) -> None:
        for name in ("index", "k", "n", "orig_len"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an int, got {value!r}")
        if not 1 <= self.k <= self.n <= 255:
            raise ValueError(f"require 1 <= k <= n <= 255, got k={self.k}, n={self.n}")
        if not 0 <= self.index < self.n:
            raise ValueError(f"index {self.index} out of range [0, {self.n})")
        if not 0 <= self.orig_len <= _U32_MAX:
            raise ValueError(f"orig_len out of u32 range: {self.orig_len}")
        if not isinstance(self.content_id, (bytes, bytearray, memoryview)):
            raise ValueError("content_id must be bytes-like")
        if len(self.content_id) != CONTENT_ID_LEN:
            raise ValueError(
                f"content_id must be {CONTENT_ID_LEN} bytes, got {len(self.content_id)}"
            )
        if not isinstance(self.payload, (bytes, bytearray, memoryview)):
            raise ValueError("payload must be bytes-like")
        if len(self.payload) > _U32_MAX:
            raise ValueError("payload too large for u32 length field")
        # Normalise bytes-like inputs to plain bytes (frozen dataclass).
        object.__setattr__(self, "content_id", bytes(self.content_id))
        object.__setattr__(self, "payload", bytes(self.payload))

    def to_bytes(self) -> bytes:
        header = _HEADER.pack(
            MAGIC,
            VERSION,
            self.index,
            self.k,
            self.n,
            self.orig_len,
            len(self.payload),
            self.content_id,
        )
        body = header + self.payload
        crc = zlib.crc32(body) & _U32_MAX
        return body + struct.pack(">I", crc)

    @classmethod
    def from_bytes(cls, blob: bytes) -> "Shard":
        if not isinstance(blob, (bytes, bytearray, memoryview)):
            raise ValueError(f"blob must be bytes-like, got {type(blob).__name__}")
        blob = bytes(blob)
        if len(blob) < HEADER_LEN + CRC_LEN:
            raise ValueError(
                f"truncated shard: {len(blob)} bytes, minimum {HEADER_LEN + CRC_LEN}"
            )
        magic, version, index, k, n, orig_len, payload_len, content_id = (
            _HEADER.unpack_from(blob)
        )
        if magic != MAGIC:
            raise ValueError(f"bad shard magic: {magic!r}")
        if version != VERSION:
            raise ValueError(f"unsupported shard version: {version}")
        expected_len = HEADER_LEN + payload_len + CRC_LEN
        if len(blob) < expected_len:
            raise ValueError(
                f"truncated shard: {len(blob)} bytes, header declares {expected_len}"
            )
        if len(blob) > expected_len:
            raise ValueError(
                f"trailing bytes after shard: {len(blob)} bytes, "
                f"header declares {expected_len}"
            )
        body, crc_bytes = blob[:-CRC_LEN], blob[-CRC_LEN:]
        (stored_crc,) = struct.unpack(">I", crc_bytes)
        actual_crc = zlib.crc32(body) & _U32_MAX
        if stored_crc != actual_crc:
            raise ValueError("shard CRC32 mismatch (corrupt shard)")
        payload = blob[HEADER_LEN : HEADER_LEN + payload_len]
        # Shard.__post_init__ validates index/k/n ranges -> ValueError.
        return cls(
            index=index,
            k=k,
            n=n,
            orig_len=orig_len,
            content_id=content_id,
            payload=payload,
        )


__all__ = ["Shard", "MAGIC", "VERSION", "HEADER_LEN", "CRC_LEN"]
