# cython: language_level=3, boundscheck=False, wraparound=False, cdivision=True
"""
PRE-1600 sponge hash — Cython C extension.
Identical output to hash_py.py but 50-200x faster.
"""

from libc.stdint cimport uint8_t, uint64_t
from libc.string cimport memcpy, memset
import struct as _struct

# ── build constants at module load (identical to hash_py.py) ──

cdef _sieve(int limit):
    cdef bytearray s = bytearray(b'\x01') * (limit + 1)
    s[0] = s[1] = 0
    cdef int i, j
    for i in range(2, int(limit**0.5) + 1):
        if s[i]:
            for j in range(i*i, limit+1, i):
                s[j] = 0
    return [i for i in range(2, limit+1) if s[i]]

def _build_constants():
    import math
    primes = _sieve(100000)
    prime_set = set(primes)
    twins = sorted({p for p in primes if (p+2) in prime_set} |
                   {p+2 for p in primes if (p+2) in prime_set})
    sbox = [0]*256
    gaps = [twins[i+1] - twins[i] for i in range(len(twins)-1)]
    for i in range(256):
        g = gaps[i % len(gaps)]
        sbox[i] = (g*37 + i*13 + twins[i % len(twins)]) & 0xFF
    available = list(range(256))
    result = [0]*256
    for i in range(256):
        idx = (sbox[i] + twins[i % len(twins)]) % len(available)
        result[i] = available[idx]
        available.pop(idx)
    sbox = result
    inv_sbox = [0]*256
    for i in range(256):
        inv_sbox[sbox[i]] = i
    rotations = [(twins[i] % 63) + 1 for i in range(16)]
    PHI64 = 0x9E3779B97F4A7C15
    add_constants = [(twins[i] * PHI64) & 0xFFFFFFFFFFFFFFFF for i in range(8)]
    weyl_constants = []
    for i in range(8):
        p = primes[i+2]
        frac = math.sqrt(p) - int(math.sqrt(p))
        weyl_constants.append(int(frac * (2**64)) & 0xFFFFFFFFFFFFFFFF)
    round_constants = [(twins[i*3]*twins[i*3+1]) & 0xFFFFFFFFFFFFFFFF for i in range(24)]
    pi_digits = [3,1,4,1,5,9,2,6,5,3,5,8,9,7,9,3,2,3,8,4,6,2,6,4,3,3,8,3,2,7,9,5,
                 0,2,8,8,4,1,9,7,1,6,9,3,9,9,3,7,5,1,0,5,8,2,0,9,7,4,9,4,4,5,9,2]
    iv = [(pi_digits[i]*29 + twins[i % len(twins)]) & 0xFF for i in range(64)]
    return {
        'sbox': bytes(sbox), 'inv_sbox': bytes(inv_sbox),
        'rotations': rotations, 'add_constants': add_constants,
        'weyl_constants': weyl_constants, 'round_constants': round_constants,
        'iv': bytes(iv),
    }

_C = _build_constants()

# ── C-level constants ──

cdef int NUM_ROUNDS = 12
cdef int RATE = 32
cdef int STATE_SIZE = 64
cdef uint64_t MASK64 = 0xFFFFFFFFFFFFFFFF

cdef uint8_t SBOX_TABLE[256]
cdef uint8_t IV_BYTES[64]
cdef uint64_t ADD_K[8]
cdef int ROT[16]
cdef uint64_t WEYL_ROUND[12][8]
cdef int ARX_RI[12][8]
cdef int ARX_AI[12][8]

# Initialize C arrays from Python constants
cdef _init_c_arrays():
    cdef int i, r
    cdef bytes sbox = _C['sbox']
    cdef bytes iv = _C['iv']
    for i in range(256):
        SBOX_TABLE[i] = sbox[i]
    for i in range(64):
        IV_BYTES[i] = iv[i]
    for i in range(8):
        ADD_K[i] = _C['add_constants'][i]
    for i in range(16):
        ROT[i] = _C['rotations'][i]
    cdef list round_k = _C['round_constants']
    cdef list weyl_k = _C['weyl_constants']
    for r in range(NUM_ROUNDS):
        rk = round_k[r % len(round_k)]
        for i in range(8):
            WEYL_ROUND[r][i] = (weyl_k[i] + rk) & MASK64
        for i in range(8):
            ARX_RI[r][i] = (r + i) % 8
            ARX_AI[r][i] = (r + i * 3) % 8

_init_c_arrays()

# ── core permutation (pure C types) ──

cdef inline uint64_t rotl64(uint64_t v, int n) noexcept nogil:
    return ((v << n) | (v >> (64 - n))) & MASK64

cdef void c_permute(uint8_t *state) noexcept nogil:
    cdef uint64_t w[8]
    cdef uint8_t b[64]
    cdef uint8_t tmp_b[64]
    cdef int r, i, j
    cdef uint64_t tmp

    # Unpack state into 8 x uint64 (little-endian)
    memcpy(w, state, 64)

    for r in range(NUM_ROUNDS):
        # ARX add
        for i in range(8):
            w[i] = (w[i] + ADD_K[ARX_AI[r][i]]) & MASK64
        # ARX rotate-xor
        for i in range(8):
            j = (i + 1) % 8
            w[i] ^= rotl64(w[j], ROT[r % 16])
        # Nonlinear mix
        for i in range(8):
            w[i] ^= (w[(i+3) % 8] & w[(i+5) % 8]) ^ w[(i+7) % 8]
        # Per-word rotation
        for i in range(8):
            w[i] = rotl64(w[i], ROT[(r + i) % 16])
        # Weyl constants
        for i in range(8):
            w[i] ^= WEYL_ROUND[r][i]
        # Pack to bytes
        memcpy(b, w, 64)
        # Byte mixing (out-of-place to match Python semantics)
        for i in range(64):
            tmp_b[i] = b[i] ^ b[(i + 13) % 64] ^ b[(i + 37) % 64]
        memcpy(b, tmp_b, 64)
        # S-box substitution
        for i in range(64):
            b[i] = SBOX_TABLE[b[i]]
        # Unpack back
        memcpy(w, b, 64)

    memcpy(state, w, 64)


def _permute(state_bytes: bytes) -> bytes:
    """Python-callable wrapper for the C permutation."""
    cdef bytearray buf = bytearray(state_bytes)
    cdef uint8_t *ptr = <uint8_t *><char *>buf
    with nogil:
        c_permute(ptr)
    return bytes(buf)


def pre256_hash(data: bytes) -> bytes:
    """PRE-1600 sponge hash. Returns 32-byte digest."""
    cdef bytearray state = bytearray(64)
    cdef int i
    for i in range(64):
        state[i] = IV_BYTES[i]

    # Pad: data || 0x01 || 0x00... to multiple of RATE
    cdef int pad_len = RATE - (len(data) + 1) % RATE
    if pad_len == RATE:
        pad_len = 0
    cdef bytes padded = data + b'\x01' + b'\x00' * pad_len

    cdef int offset
    cdef int block_len
    cdef uint8_t *state_ptr

    # Absorb
    for offset in range(0, len(padded), RATE):
        block_len = min(RATE, len(padded) - offset)
        for i in range(block_len):
            state[i] ^= padded[offset + i]
        state_ptr = <uint8_t *><char *>state
        with nogil:
            c_permute(state_ptr)

    # Squeeze (3 extra permutations)
    for _ in range(3):
        state_ptr = <uint8_t *><char *>state
        with nogil:
            c_permute(state_ptr)

    return bytes(state[:32])
