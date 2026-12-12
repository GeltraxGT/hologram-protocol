# Hologram Protocol

**Erasure-coded web: any fragment reconstructs the whole.**

Content is split into `n` coded shards (Reed–Solomon-style over GF(256),
Python stdlib only). Any `k` of `n` shards rebuild the original — fetch
shards from whoever has them, lose up to `n-k`, and nothing is lost. Like a
hologram: every piece carries the whole picture, at lower redundancy.

**Live demo:** https://geltraxgt.github.io/hologram-protocol/ — shatter a
page into shards, lose some, rebuild from the fragments. The demo really
encodes/decodes in your browser (same GF(256) math, labelled simulation;
nothing leaves the page).

![Demo: rebuilt from surviving shards](docs/screenshots/demo.png)
![Shatter and lose shards](docs/screenshots/shatter-rebuild.gif)

## How it works

- **Field:** GF(256), polynomial `0x11d`, generator 2, exp/log tables.
- **Code:** systematic Reed–Solomon. A Vandermonde matrix made systematic
  (`E = V @ V_top⁻¹`), so shards `0..k-1` are the data chunks verbatim and
  the rest are parity. Any `k` rows are invertible, so any `k` shards
  decode by matrix inversion over GF(256).
- **Shard wire format:** `HOLO` magic, version, index/k/n, original and
  payload lengths, 16-byte content id, payload, CRC32 — 36 bytes of
  metadata per shard. Parsing rejects truncation, trailing bytes, bad
  magic/version and CRC mismatch.
- **Integrity:** reconstruction verifies shard metadata against the
  manifest and the final SHA-256 of the content. Corruption is detected,
  never silently decoded into wrong bytes; with more than `k` shards it
  can route around a CRC-valid-but-wrong shard by trying other subsets.
- **Spec:** [SPEC.md](SPEC.md) (RFC-style). **Contract:** [CONTRACT.md](CONTRACT.md).

## Quickstart

```sh
git clone https://github.com/GeltraxGT/hologram-protocol.git
cd hologram-protocol
./bin/hologram demo                      # split, lose shards, rebuild
./bin/hologram encode myfile.txt --k 4 --n 7
./bin/hologram decode myfile.txt.holo.d/ # any k shard files suffice
python3 -m unittest discover -s tests    # 53 tests
python3 bench/benchmark.py               # regenerate bench/results.json
```

```python
from hologram import split, reconstruct
manifest, shards = split(b"hello hologram", k=4, n=7)
assert reconstruct(manifest, shards[3:]) == b"hello hologram"  # any 4
```

## Benchmark vs replication (real run, `bench/results.json`)

Monte Carlo, seed 20261212, 20,000 trials per row; replication compared at
**equal storage overhead** (`r = n/k` full copies), independent per-holder
loss probability `p`. Analytic probabilities in the results file match the
simulation. Reproduce: `python3 bench/benchmark.py`.

| k, n | overhead | p | hologram success | replication success |
|---|---:|---:|---:|---:|
| 4, 8 | 2× | 0.1 | 1.000 | 0.990 |
| 4, 8 | 2× | 0.3 | **0.941** | 0.909 |
| 4, 8 | 2× | 0.5 | 0.630 | **0.755** |
| 4, 12 | 3× | 0.3 | **0.999** | 0.975 |
| 4, 12 | 3× | 0.5 | **0.929** | 0.872 |
| 8, 16 | 2× | 0.3 | **0.974** | 0.911 |
| 8, 16 | 2× | 0.5 | 0.601 | **0.749** |
| 3, 9 | 3× | 0.5 | **0.912** | 0.872 |

Honest reading: erasure coding wins at moderate loss and higher overhead —
at 3× overhead and 50% holder loss it still rebuilds 93% of the time vs
87% for replication, and it tolerates `n-k` losses instead of `r-1`. But
at only 2× overhead with catastrophic 50% loss, **replication wins**
(0.755 vs 0.630): spreading thin means needing many survivors. Coding is
not universally better; it depends on the loss regime.

**Overhead bytes:** 36 B metadata per shard. At 64 KiB, k=4/n=8 total wire
bytes are 131,360 vs 131,072 for 2× replication (2.004× vs 2.000×) —
metadata vanishes at size. At 256 B it dominates: 3.125× total vs 2×
coding overhead. Small files pay for sharding.

**Speed (pure Python, median, parity-heavy decode):** 64 KiB k=4/n=8
encodes in 1.36 ms, decodes in 2.16 ms (~48 / ~30 MB/s thanks to
translation-table + big-int XOR payload combination). Fine for small
files and research; production systems use native SIMD Reed–Solomon.

## Honest limits

- **Shards are not encryption.** Systematic shards are plaintext chunks;
  anyone with `k` shards reads the content, and fewer still leak. Pair
  with encryption first if confidentiality matters.
- Pure-Python GF math; small files / research, not production storage.
- No repair locality, no streaming, no placement/transport protocol —
  shards are files/bytes; fetching them from peers is out of scope here.
- The wire format doesn't pin the parity matrix construction, so
  cross-implementation parity exchange isn't guaranteed until a future
  version pins it (flagged in SPEC.md).
- Loss model assumes independent holder failures; correlated failures
  hurt both schemes and aren't modelled.

## Future work

Pinned matrix construction for interop, encrypt-then-shard helper, repair
shards, peer fetch protocol (who has which shard), streaming encode.

MIT licensed. Part of the connections series — new ways of connecting,
each with a spec, a working implementation and an honest benchmark.
