#!/usr/bin/env python3
"""Hologram Protocol benchmark: loss tolerance / overhead / timing vs replication.

Measures, against the CONTRACT core API (hologram.protocol.split/reconstruct):

1. Reconstruction success under shard loss -- Monte Carlo with a fixed seed,
   for several (k, n) and per-holder loss probabilities, plus fixed
   loss-count scenarios. Compared against replication at (approximately)
   equal storage overhead.
2. Overhead bytes: total serialized shard bytes (wire headers included)
   vs content size.
3. Encode/decode wall time for 1 KiB / 16 KiB / 64 KiB contents.

Writes bench/results.json with methodology, seed, assumptions, and an
environment note. Usage:

    python3 bench/benchmark.py           # full run, writes results.json
    python3 bench/benchmark.py --quick   # smaller run (used by tests/CI)

Honest limits: pure-Python GF(256) math is slow; timings suit small files /
research comparison, not production storage claims. Loss numbers assume
independent per-holder losses (see ASSUMPTIONS); correlated failures break
that model for both schemes.

The pure harness functions (loss model, overhead math) take the split /
reconstruct callables as arguments so tests can exercise them with a tiny
labelled stub when the core package is not present. The CLI itself always
uses the real core package and fails loudly if it is missing -- it never
fabricates numbers.
"""

import argparse
import json
import math
import platform
import random
import statistics
import sys
import time
from pathlib import Path

SEED = 20261212
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Wire overhead per shard per CONTRACT.md: 32-byte header + 4-byte CRC32.
WIRE_OVERHEAD_BYTES = 36

ASSUMPTIONS = [
    "Independent per-holder loss: each holder (one shard, or one full "
    "replica) is lost independently with probability p. Correlated "
    "failures (same rack/provider/jurisdiction) are NOT modelled and "
    "would hurt both schemes.",
    "Equal storage overhead: replication uses r = round(n/k) full copies, "
    "so replica overhead r is compared against hologram overhead n/k; "
    "the actual overheads are reported per row (they are exactly equal "
    "when k divides n, which holds for every (k, n) benchmarked here).",
    "Holder counts differ: hologram spreads over n holders, replication "
    "over r holders, at the same per-holder loss probability p and the "
    "same total stored bytes. That spread is the mechanism being "
    "measured, not a free lunch -- it costs encode/decode compute and "
    "36 bytes of wire metadata per shard (measured separately).",
    "Fixed loss-count model: exactly L holders are lost, chosen uniformly "
    "at random. Hologram succeeds iff L <= n-k; replication succeeds iff "
    "L <= r-1 (at least one copy survives).",
    "No repair during the loss window, no partial-shard corruption "
    "(corrupt shards are detected by CRC/hash and count as lost).",
    "Timings are wall-clock medians of repeated runs on this machine, "
    "pure-Python GF(256); decode uses the last k shards (parity-heavy), "
    "not the systematic fast path, so decode cost is not understated.",
]


# --------------------------------------------------------------------------
# Loss model (pure harness logic; no core package needed)
# --------------------------------------------------------------------------

def equal_overhead_replicas(k, n):
    """Replica count r whose storage overhead r ~= hologram overhead n/k."""
    if not (1 <= k <= n):
        raise ValueError("need 1 <= k <= n")
    return max(1, round(n / k))


def hologram_success_analytic(k, n, p):
    """P(at least k of n shards survive) with per-shard loss prob p."""
    q = 1.0 - p
    return sum(
        math.comb(n, s) * q**s * p ** (n - s) for s in range(k, n + 1)
    )


def replica_success_analytic(r, p):
    """P(at least one of r replicas survives) with per-copy loss prob p."""
    return 1.0 - p**r


def monte_carlo_loss(k, n, p, trials, rng):
    """Monte Carlo success rates for hologram vs equal-overhead replication."""
    r = equal_overhead_replicas(k, n)
    holo_ok = 0
    repl_ok = 0
    for _ in range(trials):
        survivors = sum(1 for _ in range(n) if rng.random() >= p)
        if survivors >= k:
            holo_ok += 1
        if any(rng.random() >= p for _ in range(r)):
            repl_ok += 1
    return {
        "k": k,
        "n": n,
        "loss_probability_per_holder": p,
        "trials": trials,
        "hologram_overhead": n / k,
        "replicas": r,
        "replication_overhead": float(r),
        "hologram_success_monte_carlo": holo_ok / trials,
        "replication_success_monte_carlo": repl_ok / trials,
        "hologram_success_analytic": hologram_success_analytic(k, n, p),
        "replication_success_analytic": replica_success_analytic(r, p),
        "max_tolerable_losses_hologram": n - k,
        "max_tolerable_losses_replication": r - 1,
    }


def fixed_loss_count(k, n, losses, trials, rng):
    """Exactly `losses` holders lost uniformly at random, Monte Carlo."""
    r = equal_overhead_replicas(k, n)
    holo_ok = 0
    repl_ok = 0
    for _ in range(trials):
        lost_shards = set(rng.sample(range(n), min(losses, n)))
        if n - len(lost_shards) >= k:
            holo_ok += 1
        lost_copies = set(rng.sample(range(r), min(losses, r)))
        if r - len(lost_copies) >= 1:
            repl_ok += 1
    return {
        "k": k,
        "n": n,
        "replicas": r,
        "holders_lost": losses,
        "trials": trials,
        "hologram_success_monte_carlo": holo_ok / trials,
        "replication_success_monte_carlo": repl_ok / trials,
        "hologram_tolerates_this_many": losses <= n - k,
        "replication_tolerates_this_many": losses <= r - 1,
    }


def loss_benchmark(quick=False):
    rng = random.Random(SEED)
    trials = 2000 if quick else 20000
    configs = [(2, 4), (4, 8), (4, 12), (8, 16), (3, 9)]
    probabilities = [0.1, 0.3, 0.5]
    rows = [
        monte_carlo_loss(k, n, p, trials, rng)
        for (k, n) in configs
        for p in probabilities
    ]
    fixed = []
    for (k, n) in configs:
        for losses in sorted({0, n - k, n - k + 1}):
            fixed.append(fixed_loss_count(k, n, losses, trials, rng))
    return {"independent_loss": rows, "fixed_loss_count": fixed}


# --------------------------------------------------------------------------
# Overhead (uses injected split callable; real core in CLI, stub in tests)
# --------------------------------------------------------------------------

def overhead_row(content_len, shard_wire_lengths, k, n):
    """Overhead math from actual serialized shard lengths."""
    total = sum(shard_wire_lengths)
    payload_total = sum(max(0, w - WIRE_OVERHEAD_BYTES) for w in shard_wire_lengths)
    return {
        "content_bytes": content_len,
        "k": k,
        "n": n,
        "shard_wire_bytes_each": shard_wire_lengths[0] if shard_wire_lengths else 0,
        "total_shard_bytes": total,
        "wire_metadata_bytes_total": total - payload_total,
        "overhead_ratio_total_over_content": (total / content_len) if content_len else None,
        "coding_overhead_n_over_k": n / k,
        "replication_bytes_equal_overhead": equal_overhead_replicas(k, n) * content_len,
    }


def overhead_benchmark(split_fn, quick=False):
    rng = random.Random(SEED + 1)
    sizes = [256, 1024] if quick else [256, 1024, 16384, 65536]
    configs = [(4, 8), (4, 12), (8, 16)]
    rows = []
    for size in sizes:
        content = rng.randbytes(size)
        for (k, n) in configs:
            _manifest, shards = split_fn(content, k, n)
            wire = [len(s.to_bytes()) for s in shards]
            rows.append(overhead_row(size, wire, k, n))
    return rows


# --------------------------------------------------------------------------
# Timing (uses injected split/reconstruct; verified round-trip)
# --------------------------------------------------------------------------

def _median_time(fn, repeats):
    samples = []
    result = None
    for _ in range(repeats):
        start = time.perf_counter()
        result = fn()
        samples.append(time.perf_counter() - start)
    return statistics.median(samples), result


def timing_row(split_fn, reconstruct_fn, content, k, n, repeats):
    encode_s, (manifest, shards) = _median_time(
        lambda: split_fn(content, k, n), repeats
    )
    # Decode from the last k shards (parity-heavy), not systematic copies,
    # so the number does not hide behind the trivial fast path.
    subset = shards[-k:]
    decode_s, recovered = _median_time(
        lambda: reconstruct_fn(manifest, list(subset)), repeats
    )
    if recovered != content:
        raise AssertionError("reconstruction mismatch during benchmark")
    return {
        "content_bytes": len(content),
        "k": k,
        "n": n,
        "repeats": repeats,
        "decode_subset": "last k shards (parity-heavy)",
        "encode_median_seconds": encode_s,
        "decode_median_seconds": decode_s,
        "encode_bytes_per_second": len(content) / encode_s if encode_s else None,
        "decode_bytes_per_second": len(content) / decode_s if decode_s else None,
        "round_trip_verified": True,
    }


def timing_benchmark(split_fn, reconstruct_fn, quick=False):
    rng = random.Random(SEED + 2)
    if quick:
        plan = [(1024, 3), (4096, 2)]
    else:
        plan = [(1024, 20), (16384, 5), (65536, 3)]
    rows = []
    for size, repeats in plan:
        content = rng.randbytes(size)
        rows.append(timing_row(split_fn, reconstruct_fn, content, 4, 8, repeats))
    return rows


# --------------------------------------------------------------------------
# Assembly / CLI
# --------------------------------------------------------------------------

def build_results(split_fn, reconstruct_fn, quick=False):
    return {
        "benchmark": "hologram-protocol vs replication",
        "seed": SEED,
        "quick": quick,
        "methodology": (
            "Monte Carlo loss simulation with random.Random(seed); analytic "
            "binomial/replica probabilities reported alongside for cross-check. "
            "Overhead measured from actual serialized shard bytes (headers "
            "included). Timing = wall-clock median of repeats, parity-heavy "
            "decode subset, round-trip verified. Content is deterministic "
            "pseudo-random bytes from the seed."
        ),
        "assumptions": ASSUMPTIONS,
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "note": "Pure-Python GF(256), stdlib only; timings are "
                    "machine-dependent and suit small files/research, "
                    "not production storage.",
        },
        "loss": loss_benchmark(quick=quick),
        "overhead": overhead_benchmark(split_fn, quick=quick),
        "timing": timing_benchmark(split_fn, reconstruct_fn, quick=quick),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true",
                        help="smaller run (fewer trials/sizes/repeats)")
    parser.add_argument("--out", default=str(REPO_ROOT / "bench" / "results.json"),
                        help="where to write results JSON")
    args = parser.parse_args(argv)

    try:
        from hologram.protocol import reconstruct, split
    except ImportError as exc:
        print(
            "error: core package 'hologram' not available "
            f"({exc}); benchmark needs Slice A merged. "
            "Refusing to fabricate numbers.",
            file=sys.stderr,
        )
        return 1

    results = build_results(split, reconstruct, quick=args.quick)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2) + "\n")

    print(f"wrote {out} (seed={SEED}, quick={args.quick})")
    for row in results["loss"]["independent_loss"]:
        print(
            f"  k={row['k']} n={row['n']} p={row['loss_probability_per_holder']}: "
            f"hologram {row['hologram_success_monte_carlo']:.3f} vs "
            f"replication(r={row['replicas']}) "
            f"{row['replication_success_monte_carlo']:.3f}"
        )
    for row in results["timing"]:
        print(
            f"  {row['content_bytes']}B k={row['k']} n={row['n']}: "
            f"encode {row['encode_median_seconds']*1000:.2f}ms, "
            f"decode {row['decode_median_seconds']*1000:.2f}ms (median)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
