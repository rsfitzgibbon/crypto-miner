"""RandomX ctypes wrapper — binds to the compiled randomx.dll/librandomx.so."""

import ctypes
import os
import sys
from ctypes import c_void_p, c_char_p, c_size_t, c_uint, c_ulong

# ── flags ──

RANDOMX_FLAG_DEFAULT = 0
RANDOMX_FLAG_LARGE_PAGES = 1
RANDOMX_FLAG_HARD_AES = 2
RANDOMX_FLAG_FULL_MEM = 4
RANDOMX_FLAG_JIT = 8
RANDOMX_FLAG_SECURE = 16
RANDOMX_FLAG_ARGON2_SSSE3 = 32
RANDOMX_FLAG_ARGON2_AVX2 = 64
RANDOMX_FLAG_ARGON2 = 96
RANDOMX_HASH_SIZE = 32

# ── locate and load DLL ──

_LIB_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if sys.platform == "win32":
    _LIB_NAME = "randomx.dll"
    os.add_dll_directory(_LIB_DIR)
else:
    _LIB_NAME = "librandomx.so"

_LIB_PATH = os.path.join(_LIB_DIR, _LIB_NAME)
if not os.path.exists(_LIB_PATH):
    raise FileNotFoundError(
        f"RandomX library not found at {_LIB_PATH}. "
        f"Build it from randomx-src/ first."
    )

_lib = ctypes.CDLL(_LIB_PATH)

# ── bind function signatures ──

_lib.randomx_get_flags.argtypes = []
_lib.randomx_get_flags.restype = c_uint

_lib.randomx_alloc_cache.argtypes = [c_uint]
_lib.randomx_alloc_cache.restype = c_void_p

_lib.randomx_init_cache.argtypes = [c_void_p, c_char_p, c_size_t]
_lib.randomx_init_cache.restype = None

_lib.randomx_release_cache.argtypes = [c_void_p]
_lib.randomx_release_cache.restype = None

_lib.randomx_create_vm.argtypes = [c_uint, c_void_p, c_void_p]
_lib.randomx_create_vm.restype = c_void_p

_lib.randomx_vm_set_cache.argtypes = [c_void_p, c_void_p]
_lib.randomx_vm_set_cache.restype = None

_lib.randomx_destroy_vm.argtypes = [c_void_p]
_lib.randomx_destroy_vm.restype = None

_lib.randomx_calculate_hash.argtypes = [c_void_p, c_char_p, c_size_t, c_char_p]
_lib.randomx_calculate_hash.restype = None

_lib.randomx_calculate_hash_first.argtypes = [c_void_p, c_char_p, c_size_t]
_lib.randomx_calculate_hash_first.restype = None

_lib.randomx_calculate_hash_next.argtypes = [c_void_p, c_char_p, c_size_t, c_char_p]
_lib.randomx_calculate_hash_next.restype = None

_lib.randomx_calculate_hash_last.argtypes = [c_void_p, c_char_p]
_lib.randomx_calculate_hash_last.restype = None

_lib.randomx_calculate_commitment.argtypes = [c_char_p, c_size_t, c_char_p, c_char_p]
_lib.randomx_calculate_commitment.restype = None


def calculate_commitment(input_data: bytes, hash_result: bytes) -> bytes:
    """Compute RandomX V2 commitment from input and hash (required post Monero hardfork 16)."""
    output = ctypes.create_string_buffer(RANDOMX_HASH_SIZE)
    _lib.randomx_calculate_commitment(
        input_data, len(input_data), hash_result, output
    )
    return bytes(output.raw)


def get_flags() -> int:
    """Return recommended flags for this machine (HARD_AES, JIT, ARGON2_*)."""
    return _lib.randomx_get_flags()


class RandomXVM:
    """
    Manages a RandomX cache + VM pair.
    Use light mode (cache only) — each VM uses ~256 MB cache.
    Full dataset mode uses ~2 GB and is overkill for pool mining.
    """

    def __init__(self, seed_hash: bytes, flags: int | None = None):
        if flags is None:
            flags = get_flags()
        self._flags = flags
        self._cache = _lib.randomx_alloc_cache(flags)
        if not self._cache:
            raise RuntimeError("Failed to allocate RandomX cache")
        _lib.randomx_init_cache(self._cache, seed_hash, len(seed_hash))
        self._vm = _lib.randomx_create_vm(flags, self._cache, None)
        if not self._vm:
            _lib.randomx_release_cache(self._cache)
            raise RuntimeError("Failed to create RandomX VM")

    def hash(self, data: bytes) -> bytes:
        """Compute a single RandomX hash (32 bytes)."""
        output = ctypes.create_string_buffer(RANDOMX_HASH_SIZE)
        _lib.randomx_calculate_hash(self._vm, data, len(data), output)
        return bytes(output.raw)

    def update_seed(self, new_seed: bytes):
        """Re-initialize cache with a new seed hash (called every ~2048 blocks)."""
        _lib.randomx_init_cache(self._cache, new_seed, len(new_seed))
        _lib.randomx_vm_set_cache(self._vm, self._cache)

    def close(self):
        if self._vm:
            _lib.randomx_destroy_vm(self._vm)
            self._vm = None
        if self._cache:
            _lib.randomx_release_cache(self._cache)
            self._cache = None

    def __del__(self):
        self.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
