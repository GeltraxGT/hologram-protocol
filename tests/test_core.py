"""Core tests: GF(256), ReedSolomon, shard wire format, split/reconstruct."""

import hashlib
import itertools
import random
import struct
import unittest
import zlib
from dataclasses import replace

from hologram import Manifest, ReedSolomon, Shard, reconstruct, split
from hologram.gf import gf_div, gf_inv, gf_mul, gf_pow


def sample_data(length, seed=1234):
    return random.Random(seed).randbytes(length)


class GFTest(unittest.TestCase):
    def test_known_values(self):
        # 0x11d, generator 2: doubling 0x80 reduces by the polynomial.
        self.assertEqual(gf_mul(0x80, 2), 0x1D)
        self.assertEqual(gf_mul(2, 2), 4)
        self.assertEqual(gf_pow(2, 8), 0x1D)
        self.assertEqual(gf_pow(2, 255), 1)  # generator order is 255
        self.assertEqual(gf_pow(0, 0), 1)
        self.assertEqual(gf_pow(0, 5), 0)
        self.assertEqual(gf_pow(7, 0), 1)

    def test_mul_identity_and_zero(self):
        for a in range(256):
            self.assertEqual(gf_mul(a, 1), a)
            self.assertEqual(gf_mul(a, 0), 0)

    def test_inv_and_div_roundtrip(self):
        for a in range(1, 256):
            self.assertEqual(gf_mul(a, gf_inv(a)), 1)
            self.assertEqual(gf_div(a, a), 1)
            self.assertEqual(gf_div(0, a), 0)
        for a in (1, 2, 53, 200, 255):
            for b in (1, 3, 99, 254):
                self.assertEqual(gf_div(gf_mul(a, b), b), a)

    def test_generator_is_primitive(self):
        self.assertEqual(len({gf_pow(2, i) for i in range(255)}), 255)

    def test_zero_division(self):
        with self.assertRaises(ZeroDivisionError):
            gf_div(1, 0)
        with self.assertRaises(ZeroDivisionError):
            gf_inv(0)
        with self.assertRaises(ZeroDivisionError):
            gf_pow(0, -1)

    def test_out_of_range(self):
        for bad in (-1, 256, 1000):
            with self.assertRaises(ValueError):
                gf_mul(bad, 1)
            with self.assertRaises(ValueError):
                gf_inv(bad)


class ReedSolomonValidationTest(unittest.TestCase):
    def test_invalid_k_n(self):
        for k, n in [(0, 1), (2, 1), (1, 0), (1, 256), (256, 256), (-1, 4)]:
            with self.assertRaises(ValueError, msg=f"k={k} n={n}"):
                ReedSolomon(k, n)

    def test_shard_len(self):
        rs = ReedSolomon(4, 6)
        self.assertEqual(rs.shard_len(0), 1)
        self.assertEqual(rs.shard_len(1), 1)
        self.assertEqual(rs.shard_len(4), 1)
        self.assertEqual(rs.shard_len(5), 2)
        self.assertEqual(rs.shard_len(100), 25)
        with self.assertRaises(ValueError):
            rs.shard_len(-1)


class ReedSolomonRoundTripTest(unittest.TestCase):
    def assert_any_k(self, k, n, data):
        rs = ReedSolomon(k, n)
        shards = rs.encode(data)
        self.assertEqual(len(shards), n)
        for shard in shards:
            self.assertEqual(len(shard), rs.shard_len(len(data)))
        for subset in itertools.combinations(range(n), k):
            decoded = rs.decode({i: shards[i] for i in subset}, len(data))
            self.assertEqual(decoded, data, msg=f"k={k} n={n} subset={subset}")

    def test_exhaustive_small(self):
        for k, n in [(2, 4), (3, 5), (4, 6)]:
            for length in (0, 1, 2, 7, 64, 101):
                with self.subTest(k=k, n=n, length=length):
                    self.assert_any_k(k, n, sample_data(length, seed=k * 100 + length))

    def test_exhaustive_edge_shapes(self):
        self.assert_any_k(1, 1, b"")
        self.assert_any_k(1, 1, b"x")
        self.assert_any_k(1, 5, sample_data(37))  # k=1: every shard is the data
        self.assert_any_k(5, 5, sample_data(53))  # k=n: no redundancy
        self.assert_any_k(6, 6, b"")
        self.assert_any_k(2, 3, sample_data(3))

    def test_sampled_larger(self):
        k, n = 10, 16
        data = sample_data(4099, seed=99)  # odd length, not divisible by k
        rs = ReedSolomon(k, n)
        shards = rs.encode(data)
        rng = random.Random(7)
        subsets = [tuple(range(k)), tuple(range(n - k, n))]
        subsets += [tuple(sorted(rng.sample(range(n), k))) for _ in range(40)]
        # Also: more than k shards supplied.
        subsets.append(tuple(range(n)))
        for subset in subsets:
            decoded = rs.decode({i: shards[i] for i in subset}, len(data))
            self.assertEqual(decoded, data, msg=f"subset={subset}")

    def test_large_64kib(self):
        data = sample_data(64 * 1024, seed=42)
        rs = ReedSolomon(10, 16)
        shards = rs.encode(data)
        rng = random.Random(3)
        for _ in range(5):
            subset = sorted(rng.sample(range(16), 10))
            self.assertEqual(
                rs.decode({i: shards[i] for i in subset}, len(data)), data
            )

    def test_systematic_property(self):
        data = sample_data(103, seed=5)
        rs = ReedSolomon(4, 7)
        shards = rs.encode(data)
        length = rs.shard_len(len(data))
        padded = data + b"\x00" * (length * 4 - len(data))
        for i in range(4):
            self.assertEqual(shards[i], padded[i * length : (i + 1) * length])

    def test_decode_errors(self):
        rs = ReedSolomon(3, 5)
        shards = rs.encode(b"hello world!")
        with self.assertRaises(ValueError):  # too few
            rs.decode({0: shards[0], 1: shards[1]}, 12)
        with self.assertRaises(ValueError):  # index out of range
            rs.decode({0: shards[0], 1: shards[1], 5: shards[2]}, 12)
        with self.assertRaises(ValueError):  # negative index
            rs.decode({0: shards[0], 1: shards[1], -1: shards[2]}, 12)
        with self.assertRaises(ValueError):  # inconsistent length
            rs.decode({0: shards[0], 1: shards[1], 2: shards[2] + b"x"}, 12)
        with self.assertRaises(ValueError):  # truncated shard
            rs.decode({0: shards[0], 1: shards[1], 2: shards[2][:-1]}, 12)


class ShardWireFormatTest(unittest.TestCase):
    def setUp(self):
        self.manifest, self.shards = split(sample_data(100, seed=11), 4, 6)

    def test_roundtrip(self):
        for shard in self.shards:
            self.assertEqual(Shard.from_bytes(shard.to_bytes()), shard)

    def test_wire_layout(self):
        shard = self.shards[2]
        blob = shard.to_bytes()
        self.assertEqual(blob[:4], b"HOLO")
        self.assertEqual(blob[4], 1)  # version
        self.assertEqual(blob[5], 2)  # index
        self.assertEqual(blob[6], 4)  # k
        self.assertEqual(blob[7], 6)  # n
        orig_len, payload_len = struct.unpack(">II", blob[8:16])
        self.assertEqual(orig_len, 100)
        self.assertEqual(payload_len, len(shard.payload))
        self.assertEqual(blob[16:32], shard.content_id)
        self.assertEqual(blob[32 : 32 + payload_len], shard.payload)
        (crc,) = struct.unpack(">I", blob[-4:])
        self.assertEqual(crc, zlib.crc32(blob[:-4]) & 0xFFFFFFFF)
        self.assertEqual(len(blob), 32 + payload_len + 4)

    def test_flipped_payload_byte_rejected(self):
        blob = bytearray(self.shards[0].to_bytes())
        blob[40] ^= 0xFF  # inside payload
        with self.assertRaises(ValueError):
            Shard.from_bytes(bytes(blob))

    def test_flipped_header_rejected(self):
        for offset in (5, 6, 7, 10, 20):  # index, k, n, orig_len, content_id
            blob = bytearray(self.shards[0].to_bytes())
            blob[offset] ^= 0x01
            with self.assertRaises(ValueError, msg=f"offset={offset}"):
                Shard.from_bytes(bytes(blob))

    def test_bad_magic_and_version_rejected(self):
        blob = bytearray(self.shards[0].to_bytes())
        blob[0:4] = b"XXXX"
        with self.assertRaises(ValueError):
            Shard.from_bytes(bytes(blob))
        blob = bytearray(self.shards[0].to_bytes())
        blob[4] = 2
        # Fix the CRC so only the version is wrong.
        blob[-4:] = struct.pack(">I", zlib.crc32(bytes(blob[:-4])) & 0xFFFFFFFF)
        with self.assertRaises(ValueError):
            Shard.from_bytes(bytes(blob))

    def test_truncated_and_trailing_rejected(self):
        blob = self.shards[0].to_bytes()
        for cut in (0, 4, 20, 35, len(blob) - 1):
            with self.assertRaises(ValueError, msg=f"cut={cut}"):
                Shard.from_bytes(blob[:cut])
        with self.assertRaises(ValueError):
            Shard.from_bytes(blob + b"\x00")
        with self.assertRaises(ValueError):
            Shard.from_bytes(blob + blob)

    def test_invalid_shard_construction(self):
        good = self.shards[0]
        with self.assertRaises(ValueError):
            replace(good, index=6)
        with self.assertRaises(ValueError):
            replace(good, content_id=b"short")
        with self.assertRaises(ValueError):
            replace(good, k=7)  # k > n


class ProtocolTest(unittest.TestCase):
    def test_split_reconstruct_any_k(self):
        data = sample_data(1000, seed=21)
        manifest, shards = split(data, 4, 6)
        self.assertEqual(manifest.content_hash, hashlib.sha256(data).digest())
        self.assertEqual(manifest.content_id, manifest.content_hash[:16])
        for subset in itertools.combinations(range(6), 4):
            wire = [Shard.from_bytes(shards[i].to_bytes()) for i in subset]
            self.assertEqual(reconstruct(manifest, wire), data)

    def test_empty_and_one_byte(self):
        for data in (b"", b"\x00", b"a"):
            manifest, shards = split(data, 3, 5)
            self.assertEqual(reconstruct(manifest, shards[2:]), data)
            self.assertEqual(manifest.orig_len, len(data))

    def test_manifest_json_roundtrip(self):
        manifest, _ = split(sample_data(50), 4, 6)
        self.assertEqual(Manifest.from_json(manifest.to_json()), manifest)

    def test_manifest_json_rejects_garbage(self):
        for text in ("not json", "[]", "{}", '{"k": 4}'):
            with self.assertRaises(ValueError, msg=text):
                Manifest.from_json(text)
        manifest, _ = split(b"abc", 2, 3)
        tampered = manifest.to_json().replace('"k": 2', '"k": 3')
        with self.assertRaises(ValueError):  # shard_len now inconsistent
            Manifest.from_json(tampered)

    def test_wrong_content_id_rejected(self):
        _, shards_a = split(b"content A" * 10, 2, 4)
        manifest_b, _ = split(b"content B" * 10, 2, 4)
        with self.assertRaises(ValueError):
            reconstruct(manifest_b, shards_a[:2])

    def test_mismatched_k_n_orig_len_rejected(self):
        manifest, shards = split(sample_data(80), 4, 6)
        with self.assertRaises(ValueError):
            reconstruct(manifest, [replace(shards[0], k=3, n=6)] + shards[1:4])
        with self.assertRaises(ValueError):
            reconstruct(manifest, [replace(shards[0], orig_len=81)] + shards[1:4])
        with self.assertRaises(ValueError):
            reconstruct(manifest, [replace(shards[0], payload=b"short")] + shards[1:4])

    def test_too_few_and_duplicate_indices(self):
        manifest, shards = split(sample_data(80), 4, 6)
        with self.assertRaises(ValueError):
            reconstruct(manifest, shards[:3])
        # Duplicates do not count toward k.
        with self.assertRaises(ValueError):
            reconstruct(manifest, [shards[0], shards[0], shards[1], shards[2]])
        # Identical duplicates alongside enough distinct shards are harmless.
        self.assertEqual(
            reconstruct(manifest, shards[:4] + [shards[0]]),
            reconstruct(manifest, shards[:4]),
        )
        # Conflicting payloads for one index are corruption.
        evil = replace(shards[0], payload=bytes(len(shards[0].payload)))
        with self.assertRaises(ValueError):
            reconstruct(manifest, shards[:4] + [evil])

    def test_corrupt_payload_never_returns_wrong_bytes(self):
        data = sample_data(200, seed=31)
        manifest, shards = split(data, 4, 6)
        # Payload flipped but CRC recomputed: parse succeeds, so the final
        # sha256 check is what must catch it.
        bad_payload = bytes([shards[0].payload[0] ^ 0xFF]) + shards[0].payload[1:]
        evil = replace(shards[0], payload=bad_payload)
        evil = Shard.from_bytes(evil.to_bytes())
        with self.assertRaises(ValueError):
            reconstruct(manifest, [evil] + shards[1:4])
        # With spare shards available, reconstruction routes around the bad one.
        self.assertEqual(reconstruct(manifest, [evil] + shards[1:]), data)

    def test_split_validation(self):
        with self.assertRaises(ValueError):
            split(b"data", 0, 4)
        with self.assertRaises(ValueError):
            split(b"data", 5, 4)


if __name__ == "__main__":
    unittest.main()
