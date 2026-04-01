#!/usr/bin/env python3
"""
Crypto Miner — Proof-of-Work Mining System
Built on rsfitzgibbon's PRE-1600 sponge hash cryptographic primitive.

Uses the PRE-1600 heterogeneous-round sponge hash as the PoW function,
providing a novel alternative to SHA-256 mining.

Features:
  - PRE-1600 based proof-of-work
  - Multi-threaded nonce searching
  - Difficulty adjustment (every 2016 blocks)
  - Block validation & chain management
  - Mining pool simulation mode
  - Real-time hashrate monitoring
  - Persistent blockchain storage
"""

import hashlib
import json
import os
import struct
import sys
import threading
import time
from array import array
from dataclasses import dataclass, field
from typing import Optional

# ──────────────────────────────────────────────────────────────
# PRE-1600 FAST — embedded optimized hash (from pre256_fast.py)
# ──────────────────────────────────────────────────────────────

def _sieve(limit):
    s = bytearray(b'\x01') * (limit + 1)
    s[0] = s[1] = 0
    for i in range(2, int(limit**0.5) + 1):
        if s[i]:
            for j in range(i*i, limit+1, i):
                s[j] = 0
    return [i for i in range(2, limit+1) if s[i]]

def _build_constants():
    primes = _sieve(100000)
    prime_set = set(primes)
    twins = sorted({p for p in primes if (p+2) in prime_set} |
                   {p+2 for p in primes if (p+2) in prime_set})
    sbox = [0] * 256
    gaps = [twins[i+1] - twins[i] for i in range(len(twins)-1)]
    for i in range(256):
        g = gaps[i % len(gaps)]
        sbox[i] = (g * 37 + i * 13 + twins[i % len(twins)]) & 0xFF
    available = list(range(256))
    result = [0] * 256
    for i in range(256):
        idx = (sbox[i] + twins[i % len(twins)]) % len(available)
        result[i] = available[idx]
        available.pop(idx)
    sbox = result
    inv_sbox = [0] * 256
    for i in range(256):
        inv_sbox[sbox[i]] = i
    import math
    rotations = [(twins[i] % 63) + 1 for i in range(16)]
    PHI64 = 0x9E3779B97F4A7C15
    add_constants = [(twins[i] * PHI64) & 0xFFFFFFFFFFFFFFFF for i in range(8)]
    weyl_constants = []
    for i in range(8):
        p = primes[i + 2]
        frac = math.sqrt(p) - int(math.sqrt(p))
        weyl_constants.append(int(frac * (2**64)) & 0xFFFFFFFFFFFFFFFF)
    round_constants = [(twins[i*3] * twins[i*3+1]) & 0xFFFFFFFFFFFFFFFF for i in range(24)]
    pi_digits = [3,1,4,1,5,9,2,6,5,3,5,8,9,7,9,3,2,3,8,4,6,2,6,4,3,3,8,3,2,7,9,5,
                 0,2,8,8,4,1,9,7,1,6,9,3,9,9,3,7,5,1,0,5,8,2,0,9,7,4,9,4,4,5,9,2]
    iv = [(pi_digits[i] * 29 + twins[i % len(twins)]) & 0xFF for i in range(64)]
    return {
        'sbox': bytes(sbox), 'inv_sbox': bytes(inv_sbox),
        'rotations': rotations, 'add_constants': add_constants,
        'weyl_constants': weyl_constants, 'round_constants': round_constants,
        'iv': bytes(iv),
    }

C = _build_constants()
SBOX = C['sbox']
INV_SBOX = C['inv_sbox']
ROT = C['rotations']
ADD_K = C['add_constants']
WEYL_K = C['weyl_constants']
ROUND_K = C['round_constants']
IV = C['iv']
MASK64 = 0xFFFFFFFFFFFFFFFF
NUM_ROUNDS = 12
RATE = 32
STATE_SIZE = 64

_SBOX_TABLE = bytes(SBOX)
_WEYL_ROUND = []
for r in range(NUM_ROUNDS):
    rk = ROUND_K[r % len(ROUND_K)]
    _WEYL_ROUND.append(tuple((WEYL_K[i] + rk) & MASK64 for i in range(8)))
_ARX_PARAMS = []
for r in range(NUM_ROUNDS):
    ri = [(r + i) % 8 for i in range(8)]
    ai = [(r + i * 3) % 8 for i in range(8)]
    _ARX_PARAMS.append((ri, ai))

def _rotl64(v, n):
    return ((v << n) | (v >> (64 - n))) & MASK64

def _permute(state):
    w = list(struct.unpack('<8Q', state))
    for r in range(NUM_ROUNDS):
        ri, ai = _ARX_PARAMS[r]
        for i in range(8):
            w[i] = (w[i] + ADD_K[ai[i]]) & MASK64
        for i in range(8):
            j = (i + 1) % 8
            w[i] ^= _rotl64(w[j], ROT[r % 16])
        for i in range(8):
            w[i] ^= (w[(i+3) % 8] & w[(i+5) % 8]) ^ w[(i+7) % 8]
        for i in range(8):
            w[i] = _rotl64(w[i], ROT[(r + i) % 16])
        for i in range(8):
            w[i] ^= _WEYL_ROUND[r][i]
        b = bytearray(64)
        struct.pack_into('<8Q', b, 0, *w)
        b = bytes(b[i] ^ b[(i + 13) % 64] ^ b[(i + 37) % 64] for i in range(64))
        b = b.translate(_SBOX_TABLE)
        w = list(struct.unpack('<8Q', b))
    return struct.pack('<8Q', *w)

def pre256_hash(data: bytes) -> bytes:
    state = bytearray(IV)
    padded = data + b'\x01' + b'\x00' * ((RATE - (len(data) + 1) % RATE) % RATE)
    for offset in range(0, len(padded), RATE):
        block = padded[offset:offset + RATE]
        for i in range(min(len(block), RATE)):
            state[i] ^= block[i]
        state = bytearray(_permute(bytes(state)))
    for _ in range(3):
        state = bytearray(_permute(bytes(state)))
    return bytes(state[:32])


# ──────────────────────────────────────────────────────────────
# BLOCK & CHAIN
# ──────────────────────────────────────────────────────────────

@dataclass
class Block:
    index: int
    timestamp: float
    nonce: int
    prev_hash: str
    transactions: list = field(default_factory=list)
    difficulty: int = 4
    hash: str = ""

    def compute_hash(self) -> str:
        header = struct.pack('<I d Q', self.index, self.timestamp, self.nonce)
        header += bytes.fromhex(self.prev_hash)
        header += struct.pack('<I', self.difficulty)
        for tx in self.transactions:
            header += json.dumps(tx, sort_keys=True).encode()
        return pre256_hash(header).hex()

    def mine(self, difficulty: int) -> bool:
        self.difficulty = difficulty
        target = '0' * difficulty
        start = self.nonce
        self.hash = self.compute_hash()
        while not self.hash.startswith(target):
            self.nonce += 1
            self.hash = self.compute_hash()
            if self.nonce - start > 0 and (self.nonce - start) % 5000 == 0:
                return False  # yield for threaded mining
        return True

    def to_dict(self):
        return {
            'index': self.index,
            'timestamp': self.timestamp,
            'nonce': self.nonce,
            'prev_hash': self.prev_hash,
            'transactions': self.transactions,
            'difficulty': self.difficulty,
            'hash': self.hash,
        }

    @classmethod
    def from_dict(cls, d):
        return cls(**d)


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
            prev_hash='0' * 64,
            transactions=[{"from": "system", "to": "genesis", "amount": 50, "type": "coinbase"}],
            difficulty=self.difficulty,
        )
        genesis.hash = genesis.compute_hash()
        # Actually mine genesis
        target = '0' * genesis.difficulty
        while not genesis.hash.startswith(target):
            genesis.nonce += 1
            genesis.hash = genesis.compute_hash()
        self.chain.append(genesis)
        self.save()
        print(f"[GENESIS] Block 0 mined (nonce={genesis.nonce}, hash={genesis.hash[:16]}...)")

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
            # Coinbase reward
            reward = 50 >> (block.index // 210000)  # halving every 210k blocks
            if reward < 1:
                reward = 1
            block.transactions.insert(0, {
                "from": "coinbase",
                "to": miner_address,
                "amount": reward,
                "type": "coinbase",
            })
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
        if ratio > 4:
            ratio = 4
        if ratio < 0.25:
            ratio = 0.25
        new_diff = max(1, min(12, int(self.difficulty * ratio)))
        if new_diff != self.difficulty:
            print(f"[RETARGET] Difficulty {self.difficulty} → {new_diff} "
                  f"(actual={actual_time:.1f}s, expected={expected_time:.0f}s)")
            self.difficulty = new_diff

    def validate(self) -> bool:
        for i in range(1, len(self.chain)):
            curr = self.chain[i]
            prev = self.chain[i - 1]
            if curr.prev_hash != prev.hash:
                print(f"[INVALID] Block {i}: prev_hash mismatch")
                return False
            target = '0' * curr.difficulty
            if not curr.hash.startswith(target):
                print(f"[INVALID] Block {i}: hash doesn't meet difficulty")
                return False
            if curr.compute_hash() != curr.hash:
                print(f"[INVALID] Block {i}: hash doesn't match content")
                return False
        return True

    def save(self):
        data = [b.to_dict() for b in self.chain]
        tmp = self.chain_file + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(data, f)
        os.replace(tmp, self.chain_file)

    def load(self):
        if os.path.exists(self.chain_file):
            try:
                with open(self.chain_file, 'r') as f:
                    data = json.load(f)
                self.chain = [Block.from_dict(d) for d in data]
                if self.chain:
                    self.difficulty = self.chain[-1].difficulty
                print(f"[LOAD] Loaded {len(self.chain)} blocks from {self.chain_file}")
            except Exception as e:
                print(f"[LOAD] Error loading chain: {e}")
                self.chain = []


# ──────────────────────────────────────────────────────────────
# MINER — multi-threaded nonce searcher
# ──────────────────────────────────────────────────────────────

class Miner:
    def __init__(self, blockchain: Blockchain, address: str, threads: int = 4):
        self.blockchain = blockchain
        self.address = address
        self.threads = threads
        self.running = False
        self.total_hashes = 0
        self.start_time = 0
        self.found_blocks = 0
        self._hash_lock = threading.Lock()
        self._stop_event = threading.Event()

    def mine(self, max_blocks: int = 0):
        """Mine blocks. max_blocks=0 means mine forever."""
        self.running = True
        self.start_time = time.time()
        print(f"\n{'='*60}")
        print(f"  PRE-1600 CRYPTO MINER")
        print(f"  Address: {self.address}")
        print(f"  Threads: {self.threads}")
        print(f"  Difficulty: {self.blockchain.difficulty}")
        print(f"{'='*60}\n")

        blocks_mined = 0
        while self.running and (max_blocks == 0 or blocks_mined < max_blocks):
            block = self.blockchain.mine_block(self.address)
            if block is None:
                continue

            print(f"[MINE] Block #{block.index} | "
                  f"Difficulty: {block.difficulty} | "
                  f"Transactions: {len(block.transactions)}")

            found, winning_nonce = self._search_nonce(block)
            if found:
                block.nonce = winning_nonce
                block.hash = block.compute_hash()
                # Verify the hash meets difficulty
                target = '0' * block.difficulty
                if not block.hash.startswith(target):
                    print(f"  ✗ Verification failed, continuing search...\n")
                    continue
                self.blockchain.accept_block(block)
                self.found_blocks += 1
                blocks_mined += 1
                elapsed = time.time() - self.start_time
                hashrate = self.total_hashes / max(elapsed, 0.001)
                print(f"  ✓ FOUND! nonce={block.nonce} | "
                      f"hash={block.hash[:24]}... | "
                      f"rate={hashrate:.0f} H/s | "
                      f"total={self.total_hashes:,} hashes\n")
            else:
                print(f"  ✗ Interrupted\n")

        self.running = False
        elapsed = time.time() - self.start_time
        print(f"\n{'='*60}")
        print(f"  MINING COMPLETE")
        print(f"  Blocks found: {self.found_blocks}")
        print(f"  Total hashes: {self.total_hashes:,}")
        print(f"  Time: {elapsed:.1f}s")
        print(f"  Avg hashrate: {self.total_hashes/max(elapsed,0.001):.0f} H/s")
        print(f"{'='*60}\n")

    def _search_nonce(self, block: Block):
        """Multi-threaded nonce search. Returns (found, nonce)."""
        self._stop_event.clear()
        result = {'found': False, 'nonce': 0}
        block_hashes = [0]  # mutable counter for this block only
        chunk = 500  # flush hash counter every 500 nonces (~1s at current speed)

        # Pre-compute the fixed header prefix (everything except the nonce)
        prefix = struct.pack('<I d', block.index, block.timestamp)
        suffix = bytes.fromhex(block.prev_hash) + struct.pack('<I', block.difficulty)
        for tx in block.transactions:
            suffix += json.dumps(tx, sort_keys=True).encode()
        target = '0' * block.difficulty

        def worker(thread_id: int):
            nonce_start = thread_id * chunk
            local_hashes = 0
            while not self._stop_event.is_set() and not result['found']:
                for nonce in range(nonce_start, nonce_start + chunk):
                    if self._stop_event.is_set() or result['found']:
                        break
                    header = prefix + struct.pack('<Q', nonce) + suffix
                    h = pre256_hash(header).hex()
                    local_hashes += 1
                    if h.startswith(target):
                        with self._hash_lock:
                            block_hashes[0] += local_hashes
                            self.total_hashes += local_hashes
                            result['found'] = True
                            result['nonce'] = nonce
                        self._stop_event.set()
                        return
                nonce_start += self.threads * chunk
                with self._hash_lock:
                    block_hashes[0] += local_hashes
                    self.total_hashes += local_hashes
                local_hashes = 0

        threads = []
        for i in range(self.threads):
            t = threading.Thread(target=worker, args=(i,), daemon=True)
            t.start()
            threads.append(t)

        # Monitor progress — per-block stats
        start = time.time()
        while not result['found'] and not self._stop_event.is_set():
            time.sleep(1)
            elapsed = time.time() - start
            bh = block_hashes[0]
            rate = bh / max(elapsed, 0.001)
            print(f"  ⛏  {bh:>10,} hashes | {rate:>8.0f} H/s | "
                  f"{elapsed:>6.0f}s elapsed", end='\r', flush=True)

        print()  # newline after \r progress line
        for t in threads:
            t.join(timeout=2)
        return result['found'], result.get('nonce', 0)

    def stop(self):
        self.running = False
        self._stop_event.set()


# ──────────────────────────────────────────────────────────────
# POOL SIMULATION
# ──────────────────────────────────────────────────────────────

class MiningPool:
    def __init__(self, blockchain: Blockchain, payout_address: str = "pool"):
        self.blockchain = blockchain
        self.payout_address = payout_address
        self.miners: dict[str, float] = {}  # address → share count
        self.total_shares = 0

    def submit_share(self, miner_address: str, nonce: int, partial_hash: str, difficulty: int):
        """Accept a share (partial proof meeting lower difficulty)."""
        target = '0' * difficulty
        if partial_hash.startswith(target):
            self.miners[miner_address] = self.miners.get(miner_address, 0) + 1
            self.total_shares += 1
            return True
        return False

    def distribute_reward(self, block_reward: float):
        """Payout proportional to shares submitted."""
        payouts = {}
        for addr, shares in self.miners.items():
            payouts[addr] = (shares / max(self.total_shares, 1)) * block_reward
        self.miners.clear()
        self.total_shares = 0
        return payouts

    def get_stats(self):
        return {
            'total_shares': self.total_shares,
            'miners': dict(self.miners),
            'active_miners': len(self.miners),
        }


# ──────────────────────────────────────────────────────────────
# CLI
# ──────────────────────────────────────────────────────────────

def print_banner():
    print(r"""
  ██████╗██╗   ██╗██████╗ ███████╗██████╗ ██████╗ ██████╗ ██╗   ██╗██████╗ ████████╗
 ██╔════╝╚██╗ ██╔╝██╔══██╗██╔════╝██╔══██╗██╔══██╗██╔══██╗██║   ██║██╔══██╗╚══██╔══╝
 ██║      ╚████╔╝ ██████╔╝█████╗  ██████╔╝██████╔╝██║  ██║██║   ██║██████╔╝   ██║
 ██║       ╚██╔╝  ██╔══██╗██╔══╝  ██╔══██╗██╔══██╗██║  ██║██║   ██║██╔══██╗   ██║
 ╚██████╗   ██║   ██████╔╝███████╗██║  ██║██████╔╝██████╔╝╚██████╔╝██║  ██║   ██║
  ╚═════╝   ╚═╝   ╚═════╝ ╚══════╝╚═╝  ╚═╝╚═════╝ ╚═════╝  ╚═════╝ ╚═╝  ╚═╝   ╚═╝
                    Powered by PRE-1600 Sponge Hash
                    rsfitzgibbon/pre-1600
    """)


def cmd_mine(args):
    address = args.address or "miner_1"
    threads = args.threads or 4
    blocks = args.blocks or 0
    chain_file = args.chain or "blockchain.json"

    bc = Blockchain(chain_file)
    miner = Miner(bc, address, threads)

    try:
        miner.mine(max_blocks=blocks)
    except KeyboardInterrupt:
        print("\n[STOP] Mining interrupted by user")
        miner.stop()
    finally:
        print(f"[CHAIN] {len(bc.chain)} blocks | Valid: {bc.validate()}")


def cmd_validate(args):
    chain_file = args.chain or "blockchain.json"
    bc = Blockchain(chain_file)
    if bc.validate():
        print(f"[OK] Chain valid: {len(bc.chain)} blocks")
    else:
        print(f"[FAIL] Chain invalid!")
        sys.exit(1)


def cmd_info(args):
    chain_file = args.chain or "blockchain.json"
    bc = Blockchain(chain_file)
    print(f"\nBlockchain Info ({chain_file}):")
    print(f"  Blocks:      {len(bc.chain)}")
    print(f"  Difficulty:  {bc.difficulty}")
    print(f"  Pending TX:  {len(bc.pending_transactions)}")
    if bc.chain:
        latest = bc.get_latest()
        print(f"  Latest:      #{latest.index} | {latest.hash[:32]}...")
        print(f"  Genesis:     {bc.chain[0].hash[:32]}...")
    print()


def cmd_tx(args):
    chain_file = args.chain or "blockchain.json"
    bc = Blockchain(chain_file)
    tx = {
        "from": args.sender,
        "to": args.receiver,
        "amount": float(args.amount),
        "type": "transfer",
        "timestamp": time.time(),
    }
    bc.add_transaction(tx)
    bc.save()
    print(f"[TX] Added: {args.sender} → {args.receiver} ({args.amount} coins)")


def cmd_pool(args):
    address = args.address or "pool_miner"
    chain_file = args.chain or "blockchain.json"
    bc = Blockchain(chain_file)
    pool = MiningPool(bc)

    print(f"\n[POOL] Starting pool simulation...")
    print(f"  Pool address: {pool.payout_address}")

    # Simulate multiple miners submitting shares
    num_workers = int(args.workers or 3)
    num_shares = int(args.shares or 20)
    simulated_miners = [f"worker_{i}" for i in range(num_workers)]
    share_difficulty = max(1, bc.difficulty - 2)  # easier difficulty for shares

    print(f"  Workers: {num_workers} | Target shares: {num_shares} | Share difficulty: {share_difficulty}")

    shares_found = 0
    nonce = 0
    while shares_found < num_shares and nonce < 10_000_000:
        miner = simulated_miners[shares_found % num_workers]
        # Compute hash and check if it meets share difficulty
        h = pre256_hash(struct.pack('<I', nonce)).hex()
        target = '0' * share_difficulty
        if h.startswith(target):
            pool.submit_share(miner, nonce, h, share_difficulty)
            shares_found += 1
        nonce += 1

    stats = pool.get_stats()
    print(f"\n[POOL] Share statistics:")
    print(f"  Total shares: {stats['total_shares']}")
    print(f"  Active miners: {stats['active_miners']}")
    for addr, shares in sorted(stats['miners'].items()):
        print(f"    {addr}: {shares} shares ({shares/max(stats['total_shares'],1)*100:.1f}%)")

    reward = 50 >> (len(bc.chain) // 210000)
    if reward < 1:
        reward = 1
    payouts = pool.distribute_reward(reward)
    print(f"\n[POOL] Payouts ({reward} coins):")
    for addr, amount in sorted(payouts.items()):
        print(f"    {addr}: {amount:.4f} coins")
    print()


def main():
    import argparse
    print_banner()

    parser = argparse.ArgumentParser(
        description="PRE-1600 Crypto Miner — Proof-of-Work Mining System",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest='command', help='Command to run')

    # mine
    p_mine = subparsers.add_parser('mine', help='Start mining blocks')
    p_mine.add_argument('--address', '-a', help='Miner wallet address')
    p_mine.add_argument('--threads', '-t', type=int, help='Number of mining threads')
    p_mine.add_argument('--blocks', '-b', type=int, default=0, help='Blocks to mine (0=forever)')
    p_mine.add_argument('--chain', '-c', help='Blockchain file path')
    p_mine.set_defaults(func=cmd_mine)

    # validate
    p_val = subparsers.add_parser('validate', help='Validate the blockchain')
    p_val.add_argument('--chain', '-c', help='Blockchain file path')
    p_val.set_defaults(func=cmd_validate)

    # info
    p_info = subparsers.add_parser('info', help='Show blockchain info')
    p_info.add_argument('--chain', '-c', help='Blockchain file path')
    p_info.set_defaults(func=cmd_info)

    # tx
    p_tx = subparsers.add_parser('tx', help='Add a transaction')
    p_tx.add_argument('--sender', '-s', required=True, help='Sender address')
    p_tx.add_argument('--receiver', '-r', required=True, help='Receiver address')
    p_tx.add_argument('--amount', '-n', required=True, help='Amount to send')
    p_tx.add_argument('--chain', '-c', help='Blockchain file path')
    p_tx.set_defaults(func=cmd_tx)

    # pool
    p_pool = subparsers.add_parser('pool', help='Run pool simulation')
    p_pool.add_argument('--address', '-a', help='Pool address')
    p_pool.add_argument('--workers', '-w', type=int, help='Number of simulated workers')
    p_pool.add_argument('--shares', '-s', type=int, help='Number of shares to simulate')
    p_pool.add_argument('--chain', '-c', help='Blockchain file path')
    p_pool.set_defaults(func=cmd_pool)

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(0)

    args.func(args)


if __name__ == '__main__':
    main()
