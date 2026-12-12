# Hologram Protocol Specification

```
Network Working Group                                          Hologram
Request for Comments: XXXX                              Category: Informational
                                                        Version: 1 (wire)
```

## Abstract

The Hologram Protocol splits a byte string (the *content*) into `n` coded
*shards* using a Reed–Solomon-style erasure code over GF(256). Any `k` of
the `n` shards (`1 <= k <= n <= 255`) reconstruct the original content
exactly; up to `n - k` shards may be lost. Shards are self-describing
binary records carrying an index, coding parameters, a content identifier,
and a CRC-32 checksum. A small JSON *manifest* records the parameters and
the SHA-256 hash of the content so reconstruction can be verified.

This is a research / teaching protocol. The reference implementation is
pure Python (standard library only) and is slow; it suits small files, not
production storage. See §11 (Honest Limits).

## 1. Introduction

Replication stores `r` full copies and survives `r - 1` copy losses at
`r`× storage overhead. Erasure coding stores `n` shards of roughly
`len(content) / k` bytes each and survives any `n - k` shard losses at
roughly `n / k`× overhead, at the cost of encode/decode computation and
per-shard metadata. Hologram explores that trade-off for a "web where any
fragment reconstructs the whole": fetch shards from whoever has them, in
any order, and rebuild once `k` distinct shards are in hand.

The key words **MUST**, **MUST NOT**, **SHOULD**, and **MAY** below are to
be read as in RFC 2119.

## 2. Terminology

- **Content**: the original byte string, length `orig_len` (may be empty;
  see §6.3).
- **k**: reconstruction threshold — number of shards needed.
- **n**: total number of shards produced.
- **Shard**: one coded fragment, identified by an *index* in `[0, n)`.
- **Systematic shards**: indices `0 .. k-1`; their payloads are verbatim
  chunks of the (zero-padded) content.
- **Parity shards**: indices `k .. n-1`; payloads are GF(256) linear
  combinations of the systematic chunks.
- **shard_len**: payload length of every shard,
  `max(1, ceil(orig_len / k))`.
- **content_id**: first 16 bytes of `SHA-256(content)`; a short
  identifier binding shards and manifest to one content.
- **content_hash**: full `SHA-256(content)`, 32 bytes, carried only in
  the manifest.
- **Manifest**: JSON record of `k`, `n`, `orig_len`, `shard_len`,
  `content_id`, and `content_hash`.
- **Holder**: any party storing one shard (or, in the replication
  comparison, one full copy).

## 3. GF(256) Field

All coding arithmetic is in GF(2^8) with irreducible polynomial
`0x11d` (`x^8 + x^4 + x^3 + x^2 + 1`) and generator `2`. Field elements
are bytes `0..255`. Addition and subtraction are both XOR. Multiplication,
division, inverse, and power are defined by the usual log/exp-table
construction with generator 2:

- `gf_mul(a, b)`: 0 if either operand is 0, else
  `exp[(log[a] + log[b]) mod 255]`.
- `gf_div(a, b)`: MUST raise `ZeroDivisionError` for `b == 0`; 0 if
  `a == 0`, else `exp[(log[a] - log[b]) mod 255]`.
- `gf_inv(a)`: MUST raise `ZeroDivisionError` for `a == 0`.
- `gf_pow(a, p)`: repeated multiplication; `gf_pow(a, 0) == 1`
  (including `a == 0` by convention in the reference API).

Implementations MAY use tables or carry-less multiplication; results MUST
be identical.

## 4. Encoding

### 4.1 Chunking

The content is zero-padded to `k * shard_len` bytes and split into `k`
systematic chunks `D[0] .. D[k-1]`, each `shard_len` bytes. Padding is
truncated away on reconstruction using `orig_len`.

### 4.2 Encoding matrix

Encoding is defined by an `n × k` matrix `M` over GF(256). Shard `i`'s
payload byte at position `j` is

```
S[i][j] = XOR over t in [0,k) of gf_mul(M[i][t], D[t][j])
```

Requirements on `M`:

1. **Systematic**: rows `0 .. k-1` form the identity matrix, so shards
   `0 .. k-1` are the data chunks verbatim.
2. **MDS (maximum distance separable)**: every set of `k` rows of `M`
   MUST form an invertible `k × k` matrix. This is exactly the property
   that any `k` shards reconstruct the content, and that `n - k` losses
   are tolerable. Vandermonde-derived and Cauchy matrices are standard
   constructions satisfying this over GF(256) for `n <= 255`.

> Interoperability note (honest limit): the wire format (§7) carries
> `k`, `n`, and the shard index, but not the matrix coefficients.
> Two implementations using different parity-row constructions will
> produce shards that share a wire format yet do not decode each other's
> parity. A future wire version SHOULD pin one matrix construction
> (or carry a matrix identifier) before cross-implementation exchange
> is relied on. Within one implementation, the MDS property above is
> the whole contract.

### 4.3 Parameter bounds

`1 <= k <= n <= 255`; anything else MUST raise `ValueError`. The upper
bound comes from the one-byte index/`k`/`n` wire fields and the 255
non-zero field elements. `k == n` is legal and means no redundancy
(every shard required). `k == 1` means every shard is a full copy
(replication as a special case).

## 5. Decoding (Reed–Solomon core)

`ReedSolomon(k, n).decode(shards, orig_len)` takes a mapping from shard
index to payload:

1. Fewer than `k` distinct indices, an index outside `[0, n)`, or
   inconsistent payload lengths MUST raise `ValueError`.
2. Select any `k` of the supplied indices, form the corresponding
   `k × k` submatrix of `M`, invert it over GF(256) (e.g. Gauss–Jordan
   elimination), and apply the inverse to the shard payloads column-wise
   to recover `D[0] .. D[k-1]`.
3. Concatenate the chunks and truncate to `orig_len` bytes.

If more than `k` shards are supplied, an implementation MAY use any `k`
of them; the result MUST be the same when all shards are genuine (see
§9 for what happens when they are not).

## 6. Protocol Operations

### 6.1 split(content, k, n) -> (Manifest, list[Shard])

1. Compute `content_hash = SHA-256(content)` and
   `content_id = content_hash[:16]`.
2. Encode with `ReedSolomon(k, n)` into `n` payloads.
3. Emit one `Shard` per index `0 .. n-1`, each stamped with `k`, `n`,
   `orig_len`, and `content_id`, plus a `Manifest` recording `k`, `n`,
   `orig_len`, `shard_len`, `content_id`, and `content_hash`.

### 6.2 reconstruct(manifest, shards) -> bytes

See §8 for the full procedure and its verification steps. On any
mismatch it MUST raise `ValueError`; it MUST NOT return wrong bytes
silently.

### 6.3 Empty and tiny content

`shard_len` is at least 1 even for empty content, so `split(b"", k, n)`
produces `n` one-byte-payload shards and `reconstruct` returns `b""`.
For tiny content the fixed 36-byte per-shard wire overhead (§7)
dominates: Hologram is a poor fit for content smaller than a few
hundred bytes unless the loss tolerance itself is the point. The
benchmark (`bench/benchmark.py`) quantifies this overhead.

## 7. Shard Wire Format

`Shard.to_bytes()` serializes to the following layout. All multi-byte
integers are unsigned big-endian. Total size is `36 + payload_len`
bytes: a 32-byte header, the payload, and a 4-byte trailer.

| Offset | Length | Field        | Value / meaning                                  |
|-------:|-------:|--------------|--------------------------------------------------|
| 0      | 4      | magic        | ASCII `HOLO` (`48 4f 4c 4f`)                     |
| 4      | 1      | version      | `1`                                              |
| 5      | 1      | index        | shard index, `0 <= index < n`                    |
| 6      | 1      | k            | reconstruction threshold                         |
| 7      | 1      | n            | total shard count                                |
| 8      | 4      | orig_len     | u32be, length of original content                |
| 12     | 4      | payload_len  | u32be, length of payload that follows            |
| 16     | 16     | content_id   | `SHA-256(content)[:16]`                          |
| 32     | payload_len | payload | coded shard bytes (`shard_len` bytes when genuine) |
| 32+payload_len | 4 | crc32    | u32be `zlib.crc32` of all preceding bytes        |

`Shard.from_bytes(blob)` MUST raise `ValueError` on: truncation, trailing
bytes after the CRC, bad magic, unsupported version, `payload_len`
inconsistent with the blob length, or CRC mismatch. Parsing never
returns a partially-valid shard.

Per-shard metadata overhead is therefore a fixed **36 bytes** regardless
of content size. For content of length `L`, total stored bytes are
`n * (36 + max(1, ceil(L / k)))`, versus `L` for the original — the
benchmark reports this ratio measured from actual serialized shards.

## 8. Manifest and Reconstruction Procedure

### 8.1 Manifest

The manifest is a JSON object with fields:

| Field          | Type   | Meaning                                   |
|----------------|--------|-------------------------------------------|
| `k`            | int    | reconstruction threshold                  |
| `n`            | int    | total shard count                         |
| `orig_len`     | int    | original content length in bytes          |
| `shard_len`    | int    | payload length of each shard              |
| `content_id`   | bytes  | `SHA-256(content)[:16]` (16 bytes)        |
| `content_hash` | bytes  | `SHA-256(content)` (32 bytes)             |

Byte fields are encoded as hex strings in JSON. `Manifest.to_json()` /
`Manifest.from_json(text)` round-trip losslessly. The manifest is small
(~200 bytes of JSON) but is **required** for verified reconstruction: it
is the only carrier of the full content hash. Distributing the manifest
reliably (it can itself be replicated or even erasure-coded) is out of
scope; losing it means shards can be decoded but not verified against
the full hash.

### 8.2 Reconstruction procedure

Given a manifest and a list of parsed shards, `reconstruct` MUST:

1. Reject (`ValueError`) any shard whose `content_id`, `k`, `n`, or
   `orig_len` does not match the manifest. (Per-shard CRCs were already
   verified at parse time, §7.)
2. Reject duplicate-index ambiguity: distinct indices are what count;
   fewer than `k` distinct indices MUST raise `ValueError`.
3. Decode any `k` distinct shards (§5) to candidate content of length
   `orig_len`.
4. Verify `SHA-256(candidate) == manifest.content_hash`. On mismatch,
   raise `ValueError`. Only verified bytes are returned.

Step 4 is the integrity backstop: even if a corrupt or forged shard
passes its CRC (CRC-32 is trivially recomputed by an attacker, §9), the
final hash check catches a wrong reconstruction — provided the manifest
itself is authentic (§10).

## 9. Corruption and Integrity Model

- **Accidental corruption** (bit rot, truncation, torn writes): caught
  per-shard by CRC-32 at parse time, and again end-to-end by the final
  SHA-256 check. A corrupt shard is treated as a lost shard: fetch a
  different one. Corruption is *detected*, never silently decoded into
  wrong bytes.
- **Mixed content**: shards from a different content (different
  `content_id`) or different parameters are rejected before decoding.
- **Forged shards**: an attacker can mint a shard with a valid CRC and
  the right `content_id` but a wrong payload. If it is among the `k`
  shards used, decoding yields wrong bytes and step 4 of §8.2 rejects
  them — but reconstruction then *fails* rather than identifying which
  shard lied. With more than `k` shards available, a caller MAY retry
  with different subsets until the hash verifies; identifying bad
  shards systematically (e.g. via per-shard hashes in the manifest) is
  future work. Forgery is thus a denial-of-service vector, not a
  silent-corruption vector, as long as the manifest is authentic.
- **No error correction beyond erasures**: Hologram corrects *known*
  losses (missing/rejected shards) up to `n - k`. It does not locate
  unknown errors inside otherwise-valid shards beyond the hash check
  above.

## 10. Security Considerations

- **Shards are not encryption.** Anyone holding any `k` shards reads
  the full content. Worse for confidentiality, systematic shards are
  plaintext chunks verbatim: a single systematic shard leaks
  `1/k` of the content directly, and each parity shard leaks a linear
  combination. Fewer than `k` shards still leak information. Hologram
  provides *availability*, not *confidentiality*. If content is
  sensitive, encrypt it first (with a real AEAD scheme) and erasure-code
  the ciphertext; key management is out of scope.
- **Availability vs confidentiality trade-off**: lowering `k/n` (more
  redundancy) improves loss tolerance and simultaneously widens the set
  of shard combinations that reveal the content. Choose parameters for
  availability; get confidentiality from encryption, never from shard
  scarcity.
- **Manifest authenticity**: the final SHA-256 check is only as
  trustworthy as the manifest. An attacker who can substitute both
  shards and manifest can substitute content. Authenticate the manifest
  (signature, trusted channel, or a hash pinned out-of-band) wherever
  that matters. `content_id` alone (128 bits of the hash) identifies
  content but does not authenticate a manifest.
- **CRC-32 is not a MAC.** It detects accidental corruption only.
- **Denial of service**: forged/corrupt shards, withheld shards, and
  oversized `orig_len`/`payload_len` claims can waste fetch/decode
  effort. Parsers MUST bounds-check lengths against the actual blob
  before allocating (the reference parser rejects length-inconsistent
  blobs). Decoders SHOULD cap `orig_len` to a sane application limit.
- **No access control, no anonymity**: shard indices and `content_id`
  reveal that shards belong to the same content and how large it is
  (`orig_len` is in every shard header). Traffic analysis is out of
  scope.

## 11. Honest Limits

- **Speed**: the reference implementation does GF(256) math in pure
  Python, byte by byte. Encode/decode cost grows with
  `content size × (n - k)` (encode) and roughly `content size × k`
  (parity-heavy decode). Expect milliseconds for kilobytes and
  noticeably more for tens of kilobytes; measure with
  `bench/benchmark.py` rather than trusting this sentence. This suits
  small files and research, not production storage, where native
  Reed–Solomon libraries are orders of magnitude faster.
- **Small files**: 36 bytes of metadata per shard means overhead ratio
  is dominated by headers for content under ~1 KiB, especially at large
  `n`. Replication can be cheaper there.
- **No repair locality**: regenerating one lost shard requires decoding
  (fetching `k` shards), unlike locally-repairable codes. There is no
  partial/stripe-level repair.
- **No streaming**: content is held in memory whole; `orig_len` is a
  u32, capping content at 4 GiB in principle and far less in practice.
- **Matrix interoperability**: see the note in §4.2.
- **Manifest is a single point of failure** for verification (§8.1),
  and shard forgery can deny reconstruction (§9).
- **Benchmarks are comparative, not absolute**: loss-model numbers in
  `bench/results.json` assume independent per-holder losses; correlated
  failures (same rack, same provider, same jurisdiction) break that
  assumption for both Hologram and replication, and are the usual
  real-world killer.

## 12. References

- Reed & Solomon, "Polynomial Codes over Certain Finite Fields",
  J. SIAM 8(2), 1960.
- RFC 2119, "Key words for use in RFCs to Indicate Requirement Levels".
- `CONTRACT.md` in this repository — the binding API/layout contract
  this specification describes.
- `bench/benchmark.py` — loss/overhead/timing measurements vs
  replication, with methodology and seed recorded in
  `bench/results.json`.
