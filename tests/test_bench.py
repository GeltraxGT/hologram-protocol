"""Tests for bench/benchmark.py harness logic.

The core `hologram` package (Slice A) may not be present in this clone, so
overhead/timing harness tests use a tiny in-test fake/stub -- clearly
labelled below -- ONLY to exercise harness math (loss model, overhead
accounting, timing plumbing, results structure). The stub is NOT a copy of
the core and proves nothing about real encode/decode; integration runs
`python3 bench/benchmark.py` against the real core. If the real core IS
present, one extra test runs the quick benchmark end-to-end for real.
"""

import importlib.util
import math
import pathlib
import random
import unittest

ROOT = pathlib.Path(__file__).parent.parent
_spec = importlib.util.spec_from_file_location(
    "hologram_benchmark", ROOT / "bench" / "benchmark.py"
)
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


# --- Tiny fake/stub of the CONTRACT API, for harness logic ONLY. ----------
class _FakeShard:
    """36-byte fake wire header + payload; no coding whatsoever."""

    def __init__(self, payload):
        self.payload = payload

    def to_bytes(self):
        return b"\x00" * bench.WIRE_OVERHEAD_BYTES + self.payload


def _fake_split(content, k, n):
    shard_len = max(1, math.ceil(len(content) / k))
    shards = [_FakeShard(b"\x01" * shard_len) for _ in range(n)]
    return ("fake-manifest", content), shards


def _fake_reconstruct(manifest, shards):
    return manifest[1]


# ---------------------------------------------------------------------------


class LossModelTest(unittest.TestCase):
    def test_equal_overhead_replicas(self):
        self.assertEqual(bench.equal_overhead_replicas(4, 8), 2)
        self.assertEqual(bench.equal_overhead_replicas(4, 12), 3)
        self.assertEqual(bench.equal_overhead_replicas(8, 8), 1)
        with self.assertRaises(ValueError):
            bench.equal_overhead_replicas(5, 4)

    def test_analytic_endpoints(self):
        self.assertAlmostEqual(bench.hologram_success_analytic(4, 8, 0.0), 1.0)
        self.assertAlmostEqual(bench.hologram_success_analytic(4, 8, 1.0), 0.0)
        self.assertAlmostEqual(bench.replica_success_analytic(2, 0.5), 0.75)
        # k == n: all shards must survive.
        self.assertAlmostEqual(
            bench.hologram_success_analytic(4, 4, 0.5), 0.5**4
        )

    def test_monte_carlo_matches_analytic(self):
        rng = random.Random(bench.SEED)
        row = bench.monte_carlo_loss(4, 8, 0.3, 20000, rng)
        self.assertAlmostEqual(
            row["hologram_success_monte_carlo"],
            row["hologram_success_analytic"],
            delta=0.02,
        )
        self.assertAlmostEqual(
            row["replication_success_monte_carlo"],
            row["replication_success_analytic"],
            delta=0.02,
        )
        # At equal overhead (2x) and p=0.3, hologram should beat replication.
        self.assertGreater(
            row["hologram_success_analytic"],
            row["replication_success_analytic"],
        )

    def test_fixed_loss_count_thresholds(self):
        rng = random.Random(bench.SEED)
        # n-k = 4 losses: hologram always survives, replication (r=2) never.
        row = bench.fixed_loss_count(4, 8, 4, 500, rng)
        self.assertEqual(row["hologram_success_monte_carlo"], 1.0)
        self.assertEqual(row["replication_success_monte_carlo"], 0.0)
        # n-k+1 = 5 losses: hologram never survives.
        row = bench.fixed_loss_count(4, 8, 5, 500, rng)
        self.assertEqual(row["hologram_success_monte_carlo"], 0.0)
        # Zero losses: both always survive.
        row = bench.fixed_loss_count(4, 8, 0, 100, rng)
        self.assertEqual(row["hologram_success_monte_carlo"], 1.0)
        self.assertEqual(row["replication_success_monte_carlo"], 1.0)


class OverheadMathTest(unittest.TestCase):
    def test_overhead_row_math(self):
        # 1024B content, k=4 n=8: payload 256B/shard, wire 292B/shard.
        row = bench.overhead_row(1024, [292] * 8, 4, 8)
        self.assertEqual(row["total_shard_bytes"], 8 * 292)
        self.assertEqual(row["wire_metadata_bytes_total"], 8 * 36)
        self.assertAlmostEqual(
            row["overhead_ratio_total_over_content"], 8 * 292 / 1024
        )
        self.assertEqual(row["replication_bytes_equal_overhead"], 2048)

    def test_overhead_benchmark_with_stub(self):
        rows = bench.overhead_benchmark(_fake_split, quick=True)
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(
                row["wire_metadata_bytes_total"], row["n"] * bench.WIRE_OVERHEAD_BYTES
            )
            self.assertGreater(row["overhead_ratio_total_over_content"], 1.0)


class TimingHarnessTest(unittest.TestCase):
    def test_timing_row_with_stub(self):
        row = bench.timing_row(
            _fake_split, _fake_reconstruct, b"x" * 1024, 4, 8, repeats=2
        )
        self.assertTrue(row["round_trip_verified"])
        self.assertGreaterEqual(row["encode_median_seconds"], 0.0)
        self.assertGreaterEqual(row["decode_median_seconds"], 0.0)

    def test_timing_detects_mismatch(self):
        def bad_reconstruct(manifest, shards):
            return b"wrong"

        with self.assertRaises(AssertionError):
            bench.timing_row(_fake_split, bad_reconstruct, b"x" * 64, 2, 4, 1)


class ResultsStructureTest(unittest.TestCase):
    def test_build_results_quick_with_stub(self):
        results = bench.build_results(_fake_split, _fake_reconstruct, quick=True)
        self.assertEqual(results["seed"], bench.SEED)
        self.assertTrue(results["assumptions"])
        self.assertIn("methodology", results)
        self.assertIn("python", results["environment"])
        self.assertTrue(results["loss"]["independent_loss"])
        self.assertTrue(results["loss"]["fixed_loss_count"])
        self.assertTrue(results["overhead"])
        self.assertTrue(results["timing"])


class RealCoreIntegrationTest(unittest.TestCase):
    def test_quick_benchmark_against_real_core_if_present(self):
        try:
            from hologram.protocol import reconstruct, split
        except ImportError:
            self.skipTest("core hologram package not in this clone (Slice A)")
        results = bench.build_results(split, reconstruct, quick=True)
        for row in results["timing"]:
            self.assertTrue(row["round_trip_verified"])
        for row in results["overhead"]:
            self.assertEqual(
                row["wire_metadata_bytes_total"],
                row["n"] * bench.WIRE_OVERHEAD_BYTES,
            )


if __name__ == "__main__":
    unittest.main()
