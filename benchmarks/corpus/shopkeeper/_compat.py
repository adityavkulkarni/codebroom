"""Optional speedups. Every import falls back to the standard library."""
try:
    import ujson as json
except ImportError:
    import json

try:
    import numpy  # only checks that numpy is installed

    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False

try:
    from functools import cache
except ImportError:  # Python < 3.9
    from functools import lru_cache

    cache = lru_cache(maxsize=None)
