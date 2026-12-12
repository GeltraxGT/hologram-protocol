# Hologram Protocol — CONTRACT (binding for all slices)

Erasure-coded web: any fragment reconstructs the whole. Content is split
into `n` coded shards (Reed–Solomon-style over GF(256), Python stdlib only);
any `k` of `n` shards rebuild the original. Fetch shards from whoever has
them; lose up to `n-k` and nothing is lost.

## Layout

```
hologram/
  __init__.py     public API re-exports
  gf.py           GF(256) arithmetic (poly 0x11d, generator 2)
  rs.py           ReedSolomon(k, n): systematic encode / any-k decode
  shard.py        Shard dataclass + wire format (header + checksum)
  protocol.py     Manifest, split(), reconstruct(), verify helpers
bin/hologram      CLI: encode | decode | demo | bench  (exit 0/2/1)
bench/benchmark.py  loss/overhead/decode-time vs replication -> results.json
index.html        demo (Pages root), web/hologram.js, web/style.css
SPEC.md           RFC-style specification
tests/test_*.py   unittest, Python 3.10 + 3.12, stdlib only
```

## Core API (Slice A owns; B and C code against this)

```python
# hologram/gf.py
gf_mul(a: int, b: int) -> int
gf_div(a: int, b: int) -> int        # b == 0 -> ZeroDivisionError
gf_inv(a: int) -> int                 # a == 0 -> ZeroDivisionError
gf_pow(a: int, p: int) -> int

# hologram/rs.py
class ReedSolomon:
    def __init__(self, k: int, n: int)   # 1 <= k <= n <= 255 else ValueError
    k: int; n: int
    def shard_len(self, data_len: int) -> int   # ceil(data_len / k), min 1
    def encode(self, data: bytes) -> list[bytes]
        # n shards, each shard_len(len(data)) bytes; systematic:
        # shards[0:k] are the (zero-padded) data chunks verbatim.
    def decode(self, shards: dict[int, bytes], orig_len: int) -> bytes
        # any >= k distinct indices in [0, n); fewer -> ValueError;
        # inconsistent shard lengths -> ValueError; returns orig_len bytes.

# hologram/shard.py
@dataclass(frozen=True)
class Shard:
    index: int; k: int; n: int; orig_len: int
    content_id: bytes   # 16 bytes: sha256(content)[:16]
    payload: bytes
    def to_bytes(self) -> bytes
    @classmethod
    def from_bytes(cls, blob: bytes) -> "Shard"   # bad magic/checksum -> ValueError

# hologram/protocol.py
@dataclass(frozen=True)
class Manifest:
    k: int; n: int; orig_len: int; shard_len: int
    content_id: bytes          # sha256(content)[:16]
    content_hash: bytes        # sha256(content), 32 bytes
    def to_json(self) -> str
    @classmethod
    def from_json(cls, text: str) -> "Manifest"

def split(content: bytes, k: int, n: int) -> tuple[Manifest, list[Shard]]
def reconstruct(manifest: Manifest, shards: list[Shard]) -> bytes
    # verifies: matching content_id/k/n/orig_len, per-shard checksums
    # (already checked at parse), >= k distinct indices, final sha256.
    # Any mismatch/corruption -> ValueError. Never returns wrong bytes silently.
```

## Wire format (shard.to_bytes)

`HOLO` magic | u8 version=1 | u8 index | u8 k | u8 n | u32be orig_len |
u32be payload_len | 16B content_id | payload | 4B CRC32 (zlib.crc32 over
everything before it). Parsing rejects truncation, trailing bytes, bad
magic/version, CRC mismatch — all as ValueError.

## Rules for every slice

- Python stdlib only. No pip installs. Tests: `python3 -m unittest discover -s tests`.
- Honest limits stated wherever numbers appear: pure-Python GF math is
  slow; this suits small files / research, not production storage.
- Corruption must be *detected*, never silently decoded into wrong bytes.
- Demo is a labelled in-browser simulation implementing the same GF(256)
  math in JS; it must actually encode/decode, not fake the result.
- Real PRs/issues only, no backdating. Never read/print/commit credentials.
- Identity: GeltraxGT <88043201+GeltraxGT@users.noreply.github.com>.
  Push branches via `~/workspace/ci-healer-tools/api_push.py <clone> <branch> hologram-protocol`.
