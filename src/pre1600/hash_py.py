"""
PRE-1600 sponge hash — pure Python implementation.
Twin-prime S-box, ARX mixing, 12-round permutation, 64-byte state, 32-byte output.
"""

import math
import struct

# ── constant generation ──────────────────────────────────────

def _sieve(limit):
    s = bytearray(b'\x01') * (limit + 1)
    s[0] = s[1] = 0
    for i in range(2, int(limit**0.5) + 1):
        if s[i]:
            for j in range(i * i, limit + 1, i):
                s[j] = 0
    return [i for i in range(2, limit + 1) if s[i]]


def _build_constants():
    primes = _sieve(100000)
    prime_set = set(primes)
    twins = sorted(
        {p for p in primes if (p + 2) in prime_set}
        | {p + 2 for p in primes if (p + 2) in prime_set}
    )
    sbox = [0] * 256
    gaps = [twins[i + 1] - twins[i] for i in range(len(twins) - 1)]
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
    rotations = [(twins[i] % 63) + 1 for i in range(16)]
    PHI64 = 0x9E3779B97F4A7C15
    add_constants = [(twins[i] * PHI64) & 0xFFFFFFFFFFFFFFFF for i in range(8)]
    weyl_constants = []
    for i in range(8):
        p = primes[i + 2]
        frac = math.sqrt(p) - int(math.sqrt(p))
        weyl_constants.append(int(frac * (2**64)) & 0xFFFFFFFFFFFFFFFF)
    round_constants = [
        (twins[i * 3] * twins[i * 3 + 1]) & 0xFFFFFFFFFFFFFFFF for i in range(24)
    ]
    pi_digits = [
        3, 1, 4, 1, 5, 9, 2, 6, 5, 3, 5, 8, 9, 7, 9, 3,
        2, 3, 8, 4, 6, 2, 6, 4, 3, 3, 8, 3, 2, 7, 9, 5,
        0, 2, 8, 8, 4, 1, 9, 7, 1, 6, 9, 3, 9, 9, 3, 7,
        5, 1, 0, 5, 8, 2, 0, 9, 7, 4, 9, 4, 4, 5, 9, 2,
    ]
    iv = [(pi_digits[i] * 29 + twins[i % len(twins)]) & 0xFF for i in range(64)]
    return {
        "sbox": bytes(sbox),
        "inv_sbox": bytes(inv_sbox),
        "rotations": rotations,
        "add_constants": add_constants,
        "weyl_constants": weyl_constants,
        "round_constants": round_constants,
        "iv": bytes(iv),
    }


C = _build_constants()
SBOX = C["sbox"]
INV_SBOX = C["inv_sbox"]
ROT = C["rotations"]
ADD_K = C["add_constants"]
WEYL_K = C["weyl_constants"]
ROUND_K = C["round_constants"]
IV = C["iv"]
MASK64 = 0xFFFFFFFFFFFFFFFF
NUM_ROUNDS = 12
RATE = 32
STATE_SIZE = 64

_SBOX_TABLE = bytes(SBOX)
_WEYL_ROUND: list[tuple] = []
for _r in range(NUM_ROUNDS):
    _rk = ROUND_K[_r % len(ROUND_K)]
    _WEYL_ROUND.append(tuple((WEYL_K[i] + _rk) & MASK64 for i in range(8)))
_ARX_PARAMS: list[tuple] = []
for _r in range(NUM_ROUNDS):
    _ri = [(_r + i) % 8 for i in range(8)]
    _ai = [(_r + i * 3) % 8 for i in range(8)]
    _ARX_PARAMS.append((_ri, _ai))


def _rotl64(v: int, n: int) -> int:
    return ((v << n) | (v >> (64 - n))) & MASK64


def _permute(state: bytes) -> bytes:
    w = list(struct.unpack("<8Q", state))
    for r in range(NUM_ROUNDS):
        ri, ai = _ARX_PARAMS[r]
        for i in range(8):
            w[i] = (w[i] + ADD_K[ai[i]]) & MASK64
        for i in range(8):
            j = (i + 1) % 8
            w[i] ^= _rotl64(w[j], ROT[r % 16])
        for i in range(8):
            w[i] ^= (w[(i + 3) % 8] & w[(i + 5) % 8]) ^ w[(i + 7) % 8]
        for i in range(8):
            w[i] = _rotl64(w[i], ROT[(r + i) % 16])
        for i in range(8):
            w[i] ^= _WEYL_ROUND[r][i]
        b = bytearray(64)
        struct.pack_into("<8Q", b, 0, *w)
        b = bytes(b[i] ^ b[(i + 13) % 64] ^ b[(i + 37) % 64] for i in range(64))
        b = b.translate(_SBOX_TABLE)
        w = list(struct.unpack("<8Q", b))
    return struct.pack("<8Q", *w)


def pre256_hash(data: bytes) -> bytes:
    """PRE-1600 sponge hash. Returns 32-byte digest."""
    state = bytearray(IV)
    padded = data + b"\x01" + b"\x00" * ((RATE - (len(data) + 1) % RATE) % RATE)
    for offset in range(0, len(padded), RATE):
        block = padded[offset : offset + RATE]
        for i in range(min(len(block), RATE)):
            state[i] ^= block[i]
        state = bytearray(_permute(bytes(state)))
    for _ in range(3):
        state = bytearray(_permute(bytes(state)))
    return bytes(state[:32])
