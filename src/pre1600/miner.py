"""Multiprocessing PoW miner — bypasses the GIL for real parallelism."""

import multiprocessing
import struct
import json
import time
from multiprocessing import Process, Value, Queue
from ctypes import c_bool, c_uint64

from pre1600.hash import pre256_hash
from pre1600.block import Block
from pre1600.chain import Blockchain


def _worker(
    prefix: bytes,
    suffix: bytes,
    target: str,
    nonce_start: int,
    chunk: int,
    num_workers: int,
    found_flag,       # multiprocessing.Value(c_bool)
    winning_nonce,    # multiprocessing.Value(c_uint64)
    hash_queue: Queue,
):
    """Worker process: search nonce range, report hashes via queue."""
    nonce = nonce_start
    local_hashes = 0
    report_interval = 500

    while not found_flag.value:
        for n in range(nonce, nonce + chunk):
            if found_flag.value:
                hash_queue.put(local_hashes)
                return
            header = prefix + struct.pack("<Q", n) + suffix
            h = pre256_hash(header).hex()
            local_hashes += 1
            if h.startswith(target):
                found_flag.value = True
                winning_nonce.value = n
                hash_queue.put(local_hashes)
                return
        nonce += num_workers * chunk
        if local_hashes >= report_interval:
            hash_queue.put(local_hashes)
            local_hashes = 0

    # Flush remaining
    if local_hashes > 0:
        hash_queue.put(local_hashes)


class Miner:
    def __init__(self, blockchain: Blockchain, address: str, workers: int = 0):
        self.blockchain = blockchain
        self.address = address
        self.workers = workers or max(1, multiprocessing.cpu_count() - 1)
        self.running = False
        self.total_hashes = 0
        self.found_blocks = 0

    def mine(self, max_blocks: int = 0):
        """Mine blocks. max_blocks=0 means mine forever."""
        self.running = True
        start_time = time.time()
        print(f"\n{'=' * 60}")
        print(f"  PRE-1600 CRYPTO MINER (multiprocessing)")
        print(f"  Address:  {self.address}")
        print(f"  Workers:  {self.workers}")
        print(f"  Difficulty: {self.blockchain.difficulty}")
        print(f"  Hash backend: {_get_backend()}")
        print(f"{'=' * 60}\n")

        blocks_mined = 0
        while self.running and (max_blocks == 0 or blocks_mined < max_blocks):
            block = self.blockchain.mine_block(self.address)
            if block is None:
                continue

            print(
                f"[MINE] Block #{block.index} | "
                f"Difficulty: {block.difficulty} | "
                f"TXs: {len(block.transactions)}"
            )

            found, nonce, block_hashes = self._search_nonce(block)
            self.total_hashes += block_hashes

            if found:
                block.nonce = nonce
                block.hash = block.compute_hash()
                target = "0" * block.difficulty
                if not block.hash.startswith(target):
                    print(f"  x Verification failed, retrying...\n")
                    continue
                self.blockchain.accept_block(block)
                self.found_blocks += 1
                blocks_mined += 1
                elapsed = time.time() - start_time
                hashrate = self.total_hashes / max(elapsed, 0.001)
                print(
                    f"  + FOUND! nonce={block.nonce} | "
                    f"hash={block.hash[:24]}... | "
                    f"rate={hashrate:.0f} H/s | "
                    f"total={self.total_hashes:,} hashes\n"
                )
            else:
                print(f"  x Interrupted\n")

        self.running = False
        elapsed = time.time() - start_time
        print(f"\n{'=' * 60}")
        print(f"  MINING COMPLETE")
        print(f"  Blocks found: {self.found_blocks}")
        print(f"  Total hashes: {self.total_hashes:,}")
        print(f"  Time: {elapsed:.1f}s")
        print(f"  Avg hashrate: {self.total_hashes / max(elapsed, 0.001):.0f} H/s")
        print(f"{'=' * 60}\n")

    def _search_nonce(self, block: Block) -> tuple[bool, int, int]:
        """Multiprocessing nonce search. Returns (found, nonce, total_hashes)."""
        # Pre-compute fixed header parts
        prefix = struct.pack("<I d", block.index, block.timestamp)
        block.merkle = block.compute_merkle()
        suffix = (
            bytes.fromhex(block.prev_hash)
            + bytes.fromhex(block.merkle)
            + struct.pack("<I", block.difficulty)
        )
        target = "0" * block.difficulty
        chunk = 500

        found_flag = Value(c_bool, False)
        winning_nonce = Value(c_uint64, 0)
        hash_queue: Queue = Queue()

        processes = []
        for i in range(self.workers):
            p = Process(
                target=_worker,
                args=(
                    prefix,
                    suffix,
                    target,
                    i * chunk,
                    chunk,
                    self.workers,
                    found_flag,
                    winning_nonce,
                    hash_queue,
                ),
                daemon=True,
            )
            p.start()
            processes.append(p)

        # Monitor progress
        block_hashes = 0
        start = time.time()
        while not found_flag.value:
            # Drain hash counts from queue
            while not hash_queue.empty():
                try:
                    block_hashes += hash_queue.get_nowait()
                except Exception:
                    break
            elapsed = time.time() - start
            rate = block_hashes / max(elapsed, 0.001)
            print(
                f"  #  {block_hashes:>10,} hashes | {rate:>8.0f} H/s | "
                f"{elapsed:>6.0f}s elapsed",
                end="\r",
                flush=True,
            )
            time.sleep(0.5)

        # Drain remaining queue entries
        for p in processes:
            p.join(timeout=3)
        while not hash_queue.empty():
            try:
                block_hashes += hash_queue.get_nowait()
            except Exception:
                break

        print()  # newline after \r progress line
        return found_flag.value, winning_nonce.value, block_hashes

    def stop(self):
        self.running = False


def _get_backend() -> str:
    from pre1600.hash import BACKEND
    return BACKEND
