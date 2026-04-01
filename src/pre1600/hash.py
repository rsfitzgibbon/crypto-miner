"""
PRE-1600 hash — auto-selects C extension or pure Python fallback.
"""

try:
    from pre1600.hash_c import pre256_hash, _permute  # type: ignore[import-not-found]
    BACKEND = "cython"
except ImportError:
    from pre1600.hash_py import pre256_hash, _permute  # type: ignore[assignment]
    BACKEND = "python"

__all__ = ["pre256_hash", "_permute", "BACKEND"]
