"""Hologram Protocol: erasure-coded content, any k of n shards rebuild it.

Public API re-exports (see CONTRACT.md).  Pure-Python GF(256) math is slow;
this suits small files / research, not production storage.
"""

from .gf import gf_div, gf_inv, gf_mul, gf_pow
from .protocol import Manifest, reconstruct, split
from .rs import ReedSolomon
from .shard import Shard

__all__ = [
    "gf_mul",
    "gf_div",
    "gf_inv",
    "gf_pow",
    "ReedSolomon",
    "Shard",
    "Manifest",
    "split",
    "reconstruct",
]
