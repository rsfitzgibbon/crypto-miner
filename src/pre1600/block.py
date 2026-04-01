"""Block dataclass with Merkle root support."""

import json
import struct
from dataclasses import dataclass, field

from pre1600.hash import pre256_hash


def merkle_root(tx_hashes: list[bytes]) -> bytes:
    """Compute binary Merkle root from a list of transaction hashes."""
    if not tx_hashes:
        return b"\x00" * 32
    level = list(tx_hashes)
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])  # duplicate last for odd count
        next_level = []
        for i in range(0, len(level), 2):
            next_level.append(pre256_hash(level[i] + level[i + 1]))
        level = next_level
    return level[0]


@dataclass
class Block:
    index: int
    timestamp: float
    nonce: int
    prev_hash: str
    transactions: list = field(default_factory=list)
    difficulty: int = 4
    hash: str = ""
    merkle: str = ""

    def compute_merkle(self) -> str:
        """Compute Merkle root of this block's transactions."""
        tx_hashes = []
        for tx in self.transactions:
            if hasattr(tx, "serialize"):
                tx_bytes = tx.serialize()
            else:
                tx_bytes = json.dumps(tx, sort_keys=True).encode()
            tx_hashes.append(pre256_hash(tx_bytes))
        return merkle_root(tx_hashes).hex()

    def compute_hash(self) -> str:
        """Hash the block header (index, timestamp, nonce, prev_hash, merkle_root, difficulty)."""
        self.merkle = self.compute_merkle()
        header = struct.pack("<I d Q", self.index, self.timestamp, self.nonce)
        header += bytes.fromhex(self.prev_hash)
        header += bytes.fromhex(self.merkle)
        header += struct.pack("<I", self.difficulty)
        return pre256_hash(header).hex()

    def mine(self, difficulty: int) -> bool:
        self.difficulty = difficulty
        target = "0" * difficulty
        start = self.nonce
        self.hash = self.compute_hash()
        while not self.hash.startswith(target):
            self.nonce += 1
            self.hash = self.compute_hash()
            if self.nonce - start > 0 and (self.nonce - start) % 5000 == 0:
                return False  # yield for threaded mining
        return True

    def to_dict(self) -> dict:
        txs = []
        for tx in self.transactions:
            if hasattr(tx, "to_dict"):
                txs.append(tx.to_dict())
            else:
                txs.append(tx)
        return {
            "index": self.index,
            "timestamp": self.timestamp,
            "nonce": self.nonce,
            "prev_hash": self.prev_hash,
            "transactions": txs,
            "difficulty": self.difficulty,
            "hash": self.hash,
            "merkle": self.merkle,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Block":
        return cls(
            index=d["index"],
            timestamp=d["timestamp"],
            nonce=d["nonce"],
            prev_hash=d["prev_hash"],
            transactions=d.get("transactions", []),
            difficulty=d.get("difficulty", 4),
            hash=d.get("hash", ""),
            merkle=d.get("merkle", ""),
        )
