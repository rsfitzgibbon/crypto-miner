"""Transaction mempool — validation, fee sorting, eviction."""

import threading
from typing import Optional

from pre1600.transaction import Transaction


class Mempool:
    MAX_SIZE = 5000

    def __init__(self):
        self._pool: dict[str, Transaction] = {}  # tx_hash → Transaction
        self._lock = threading.Lock()

    def add(self, tx: Transaction, balances: dict[str, int] | None = None) -> tuple[bool, str]:
        """
        Validate and add a transaction. Returns (success, reason).
        balances: {address: available_balance} for balance checking.
        """
        tx_hash = tx.tx_hash()

        with self._lock:
            # Duplicate check
            if tx_hash in self._pool:
                return False, "duplicate"

            # Signature check
            if not tx.verify():
                return False, "invalid signature"

            # Balance check (optional — caller provides current balances)
            if balances is not None and tx.sender != "coinbase":
                available = balances.get(tx.sender, 0)
                # Subtract pending TXs from same sender
                for pending in self._pool.values():
                    if pending.sender == tx.sender:
                        available -= pending.amount + pending.fee
                if available < tx.amount + tx.fee:
                    return False, "insufficient balance"

            # Evict lowest-fee TX if at capacity
            if len(self._pool) >= self.MAX_SIZE:
                self._evict_lowest_fee()

            self._pool[tx_hash] = tx
            return True, "ok"

    def remove(self, tx_hash: str) -> Optional[Transaction]:
        with self._lock:
            return self._pool.pop(tx_hash, None)

    def remove_batch(self, tx_hashes: list[str]) -> None:
        """Remove multiple TXs (e.g., after a block is mined)."""
        with self._lock:
            for h in tx_hashes:
                self._pool.pop(h, None)

    def get_top_transactions(self, max_count: int = 100) -> list[Transaction]:
        """Return highest-fee transactions for block assembly."""
        with self._lock:
            txs = sorted(self._pool.values(), key=lambda t: t.fee, reverse=True)
            return txs[:max_count]

    def _evict_lowest_fee(self):
        """Drop the lowest-fee transaction. Must be called under lock."""
        if not self._pool:
            return
        worst_hash = min(self._pool, key=lambda h: self._pool[h].fee)
        del self._pool[worst_hash]

    @property
    def size(self) -> int:
        return len(self._pool)

    def get_all(self) -> list[Transaction]:
        with self._lock:
            return list(self._pool.values())
