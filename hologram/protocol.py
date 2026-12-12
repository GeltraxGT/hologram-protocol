"""Manifest, split() and reconstruct(): the content-level protocol.

``split`` hashes the content (sha256), erasure-codes it into n shards and
returns a Manifest describing how to put it back together.  ``reconstruct``
verifies every shard against the manifest (content_id / k / n / orig_len /
payload length; per-shard CRC32 was already checked at parse time), requires
>= k distinct indices, decodes, and finally checks the full sha256 of the
result.  Any mismatch raises ValueError -- wrong bytes are never returned
silently.

If more than k shards are supplied and the first decode attempt fails the
final hash check (e.g. one shard has a valid CRC but wrong payload), other
k-subsets are tried (bounded) before giving up, so a single bad shard among
many does not doom reconstruction.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from dataclasses import dataclass

from .rs import ReedSolomon
from .shard import Shard

# Upper bound on extra subset attempts when the first decode fails its hash
# check.  Keeps worst-case work predictable on adversarial inputs.
_MAX_SUBSET_ATTEMPTS = 100


@dataclass(frozen=True)
class Manifest:
    k: int
    n: int
    orig_len: int
    shard_len: int
    content_id: bytes  # sha256(content)[:16]
    content_hash: bytes  # sha256(content), 32 bytes

    def __post_init__(self) -> None:
        for name in ("k", "n", "orig_len", "shard_len"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an int, got {value!r}")
        if not 1 <= self.k <= self.n <= 255:
            raise ValueError(f"require 1 <= k <= n <= 255, got k={self.k}, n={self.n}")
        if self.orig_len < 0:
            raise ValueError(f"orig_len must be >= 0, got {self.orig_len}")
        expected_shard_len = max(1, -(-self.orig_len // self.k))
        if self.shard_len != expected_shard_len:
            raise ValueError(
                f"shard_len {self.shard_len} inconsistent with orig_len "
                f"{self.orig_len} and k {self.k} (expected {expected_shard_len})"
            )
        for name, want in (("content_id", 16), ("content_hash", 32)):
            value = getattr(self, name)
            if not isinstance(value, (bytes, bytearray, memoryview)):
                raise ValueError(f"{name} must be bytes-like")
            if len(value) != want:
                raise ValueError(f"{name} must be {want} bytes, got {len(value)}")
            object.__setattr__(self, name, bytes(value))
        if self.content_id != self.content_hash[:16]:
            raise ValueError("content_id must equal content_hash[:16]")

    def to_json(self) -> str:
        return json.dumps(
            {
                "k": self.k,
                "n": self.n,
                "orig_len": self.orig_len,
                "shard_len": self.shard_len,
                "content_id": self.content_id.hex(),
                "content_hash": self.content_hash.hex(),
            },
            indent=2,
            sort_keys=True,
        )

    @classmethod
    def from_json(cls, text: str) -> "Manifest":
        if not isinstance(text, str):
            raise ValueError(f"manifest JSON must be str, got {type(text).__name__}")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid manifest JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("manifest JSON must be an object")
        try:
            k = data["k"]
            n = data["n"]
            orig_len = data["orig_len"]
            shard_len = data["shard_len"]
            content_id = bytes.fromhex(data["content_id"])
            content_hash = bytes.fromhex(data["content_hash"])
        except KeyError as exc:
            raise ValueError(f"manifest JSON missing field: {exc}") from exc
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid manifest field: {exc}") from exc
        # __post_init__ validates ranges, lengths and consistency.
        return cls(
            k=k,
            n=n,
            orig_len=orig_len,
            shard_len=shard_len,
            content_id=content_id,
            content_hash=content_hash,
        )


def split(content: bytes, k: int, n: int) -> tuple[Manifest, list[Shard]]:
    """Split ``content`` into a manifest plus n coded shards (any k rebuild)."""
    if not isinstance(content, (bytes, bytearray, memoryview)):
        raise ValueError(f"content must be bytes-like, got {type(content).__name__}")
    content = bytes(content)
    if len(content) > 0xFFFFFFFF:
        raise ValueError("content too large for u32 orig_len field")
    codec = ReedSolomon(k, n)  # validates 1 <= k <= n <= 255
    digest = hashlib.sha256(content).digest()
    payloads = codec.encode(content)
    manifest = Manifest(
        k=k,
        n=n,
        orig_len=len(content),
        shard_len=codec.shard_len(len(content)),
        content_id=digest[:16],
        content_hash=digest,
    )
    shards = [
        Shard(
            index=i,
            k=k,
            n=n,
            orig_len=len(content),
            content_id=digest[:16],
            payload=payloads[i],
        )
        for i in range(n)
    ]
    return manifest, shards


def reconstruct(manifest: Manifest, shards: list[Shard]) -> bytes:
    """Rebuild content from >= k distinct shards, fully verified.

    Raises ValueError on any mismatch/corruption; never returns wrong bytes.
    """
    if not isinstance(manifest, Manifest):
        raise ValueError(f"manifest must be a Manifest, got {type(manifest).__name__}")
    by_index: dict[int, bytes] = {}
    for shard in shards:
        if not isinstance(shard, Shard):
            raise ValueError(f"expected Shard, got {type(shard).__name__}")
        if shard.content_id != manifest.content_id:
            raise ValueError(
                f"shard {shard.index} content_id does not match manifest"
            )
        if shard.k != manifest.k or shard.n != manifest.n:
            raise ValueError(
                f"shard {shard.index} k/n ({shard.k}/{shard.n}) does not match "
                f"manifest ({manifest.k}/{manifest.n})"
            )
        if shard.orig_len != manifest.orig_len:
            raise ValueError(
                f"shard {shard.index} orig_len {shard.orig_len} does not match "
                f"manifest {manifest.orig_len}"
            )
        if len(shard.payload) != manifest.shard_len:
            raise ValueError(
                f"shard {shard.index} payload length {len(shard.payload)} does "
                f"not match manifest shard_len {manifest.shard_len}"
            )
        previous = by_index.get(shard.index)
        if previous is not None and previous != shard.payload:
            raise ValueError(f"conflicting payloads for shard index {shard.index}")
        by_index[shard.index] = shard.payload

    if len(by_index) < manifest.k:
        raise ValueError(
            f"need at least k={manifest.k} distinct shards, got {len(by_index)}"
        )

    codec = ReedSolomon(manifest.k, manifest.n)
    indices = sorted(by_index)
    # Prefer the systematic shards when available (cheapest decode), then
    # fall back to other subsets if the hash check fails.
    if all(i in by_index for i in range(manifest.k)):
        first = tuple(range(manifest.k))
    else:
        first = tuple(indices[: manifest.k])

    attempts = 0
    for subset in itertools.chain(
        [first], (s for s in itertools.combinations(indices, manifest.k) if s != first)
    ):
        attempts += 1
        if attempts > _MAX_SUBSET_ATTEMPTS:
            break
        candidate = codec.decode(
            {i: by_index[i] for i in subset}, manifest.orig_len
        )
        if hashlib.sha256(candidate).digest() == manifest.content_hash:
            return candidate
    raise ValueError(
        "reconstructed content failed sha256 verification "
        "(corrupt shard payloads); refusing to return wrong bytes"
    )


__all__ = ["Manifest", "split", "reconstruct"]
