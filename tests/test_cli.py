"""CLI tests: encode/decode/demo/bench exit codes and round-trips."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "bin" / "hologram"


def run_cli(*args, cwd=None):
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        capture_output=True,
        text=True,
        cwd=cwd,
        check=False,
    )


class CLITest(unittest.TestCase):
    def test_encode_decode_roundtrip_with_loss(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "note.txt"
            content = b"erasure coding keeps this alive\n" * 40
            source.write_bytes(content)
            out_dir = tmp / "note.holo.d"

            result = run_cli(
                "encode", str(source), "--k", "4", "--n", "6", "--out", str(out_dir)
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((out_dir / "manifest.json").exists())
            shard_files = sorted(out_dir.glob("shard-*.holo"))
            self.assertEqual(len(shard_files), 6)

            # Lose two shards; decode from the surviving four.
            recovered = tmp / "recovered.txt"
            survivors = [str(p) for p in shard_files[2:]]
            result = run_cli(
                "decode",
                str(out_dir / "manifest.json"),
                *survivors,
                "--out",
                str(recovered),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(recovered.read_bytes(), content)

            # Directory form auto-discovers manifest + shards.
            recovered2 = tmp / "recovered2.txt"
            result = run_cli("decode", str(out_dir), "--out", str(recovered2))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(recovered2.read_bytes(), content)

    def test_decode_too_few_shards_exit_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            source = tmp / "a.bin"
            source.write_bytes(b"x" * 100)
            out_dir = tmp / "a.holo.d"
            self.assertEqual(
                run_cli("encode", str(source), "--out", str(out_dir)).returncode, 0
            )
            shard_files = sorted(out_dir.glob("shard-*.holo"))
            result = run_cli(
                "decode",
                str(out_dir / "manifest.json"),
                str(shard_files[0]),
                "--out",
                str(tmp / "out.bin"),
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("error", result.stderr)

    def test_encode_missing_file_exit_1(self):
        result = run_cli("encode", "/nonexistent/definitely-missing.bin")
        self.assertEqual(result.returncode, 1)

    def test_usage_errors_exit_2(self):
        self.assertEqual(run_cli().returncode, 2)
        self.assertEqual(run_cli("frobnicate").returncode, 2)
        self.assertEqual(run_cli("encode").returncode, 2)

    def test_demo(self):
        result = run_cli("demo")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("lost shards", result.stdout)
        self.assertIn("demo OK", result.stdout)

    def test_bench_without_benchmark_module_exit_2(self):
        if (ROOT / "bench" / "benchmark.py").exists():
            self.skipTest("bench/benchmark.py present; delegation covered elsewhere")
        result = run_cli("bench")
        self.assertEqual(result.returncode, 2)
        self.assertIn("benchmark.py", result.stderr)


if __name__ == "__main__":
    unittest.main()
