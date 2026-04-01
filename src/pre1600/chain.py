"""Blockchain — chain management, persistence, difficulty retargeting."""

import json
import os
import threading
import time
from typing import Optional

from pre1600.block import Block


class Blockchain:
    def __init__(self, chain_file: str = "blockchain.json"):
        self.chain_file = chain_file
        self.chain: list[Block] = []
        self.difficulty = 4
        self.block_time = 30  # target seconds per block
        self.retarget_interval = 10  # blocks between difficulty adjustments
        self.pending_transactions: list[dict] = []
        self._lock = threading.Lock()
        self.load()
        if not self.chain:
            self._create_genesis()

    def _create_genesis(self):
        genesis = Block(
            index=0,
            timestamp=time.time(),
            nonce=0,
            prev_hash="0" * 64,
            transactions=[
                {"from": "system", "to": "genesis", "amount": 50, "type": "coinbase"}
            ],
            difficulty=self.difficulty,
        )
        genesis.hash = genesis.compute_hash()
        target = "0" * genesis.difficulty
        while not genesis.hash.startswith(target):
            genesis.nonce += 1
            genesis.hash = genesis.compute_hash()
        self.chain.append(genesis)
        self.save()
        print(
            f"[GENESIS] Block 0 mined (nonce={genesis.nonce}, hash={genesis.hash[:16]}...)"
        )

    def get_latest(self) -> Block:
        return self.chain[-1]

    def add_transaction(self, tx: dict):
        with self._lock:
            self.pending_transactions.append(tx)

    def mine_block(self, miner_address: str) -> Optional[Block]:
        with self._lock:
            latest = self.get_latest()
            block = Block(
                index=latest.index + 1,
                timestamp=time.time(),
                nonce=0,
                prev_hash=latest.hash,
                transactions=list(self.pending_transactions),
                difficulty=self.difficulty,
            )
            # Coinbase reward with halving every 210k blocks
            reward = 50 >> (block.index // 210000)
            if reward < 1:
                reward = 1
            block.transactions.insert(
                0,
                {
                    "from": "coinbase",
                    "to": miner_address,
                    "amount": reward,
                    "type": "coinbase",
                },
            )
            self.pending_transactions.clear()
        return block

    def accept_block(self, block: Block):
        with self._lock:
            self.chain.append(block)
            self._retarget()
            self.save()

    def _retarget(self):
        if len(self.chain) % self.retarget_interval != 0 or len(self.chain) < 2:
            return
        lookback = self.retarget_interval
        if len(self.chain) <= lookback:
            return
        prev = self.chain[-(lookback + 1)]
        latest = self.chain[-1]
        actual_time = latest.timestamp - prev.timestamp
        expected_time = self.block_time * lookback
        if actual_time == 0:
            actual_time = 1
        ratio = expected_time / actual_time
        ratio = max(0.25, min(4.0, ratio))
        new_diff = max(1, min(12, int(self.difficulty * ratio)))
        if new_diff != self.difficulty:
            print(
                f"[RETARGET] Difficulty {self.difficulty} -> {new_diff} "
                f"(actual={actual_time:.1f}s, expected={expected_time:.0f}s)"
            )
            self.difficulty = new_diff

    def validate(self) -> bool:
        for i in range(1, len(self.chain)):
            curr = self.chain[i]
            prev = self.chain[i - 1]
            if curr.prev_hash != prev.hash:
                print(f"[INVALID] Block {i}: prev_hash mismatch")
                return False
            target = "0" * curr.difficulty
            if not curr.hash.startswith(target):
                print(f"[INVALID] Block {i}: hash doesn't meet difficulty")
                return False
            if curr.compute_hash() != curr.hash:
                print(f"[INVALID] Block {i}: hash doesn't match content")
                return False
        return True

    def save(self):
        data = [b.to_dict() for b in self.chain]
        tmp = self.chain_file + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, self.chain_file)

    def load(self):
        if os.path.exists(self.chain_file):
            try:
                with open(self.chain_file, "r") as f:
                    data = json.load(f)
                self.chain = [Block.from_dict(d) for d in data]
                if self.chain:
                    self.difficulty = self.chain[-1].difficulty
                print(f"[LOAD] Loaded {len(self.chain)} blocks from {self.chain_file}")
            except Exception as e:
                print(f"[LOAD] Error loading chain: {e}")
                self.chain = []

    def get_balance(self, address: str) -> int:
        """Calculate balance by replaying all transactions."""
        balance = 0
        for block in self.chain:
            for tx in block.transactions:
                if isinstance(tx, dict):
                    if tx.get("to") == address:
                        balance += int(tx.get("amount", 0))
                    if tx.get("from") == address:
                        balance -= int(tx.get("amount", 0))
        return balance
