"""Build script for Cython extension. Run: pip install -e .[dev]"""
import os
from setuptools import setup, find_packages

try:
    from Cython.Build import cythonize
    ext_modules = cythonize(
        "src/pre1600/hash_c.pyx",
        compiler_directives={
            "language_level": "3",
            "boundscheck": False,
            "wraparound": False,
        },
    )
except ImportError:
    ext_modules = []
    print("[WARN] Cython not found — building without C extension (pure Python fallback)")

setup(
    ext_modules=ext_modules,
)
