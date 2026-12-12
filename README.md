# Hologram Protocol

Erasure-coded web: any fragment reconstructs the whole.

Content is split into `n` coded shards (Reed–Solomon-style over GF(256),
Python stdlib only); any `k` of `n` shards rebuild the original. Fetch
shards from whoever has them; lose up to `n-k` and nothing is lost.

> Research example. Pure-Python GF(256) math is slow; this suits small
> files and learning, not production storage. See `SPEC.md` and
> `CONTRACT.md`.

Live demo: https://geltraxgt.github.io/hologram-protocol/

MIT licensed.
