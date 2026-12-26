import math
import re
from collections import Counter

from app.core.security import digest


def embed(s):
    # Local hashed lexical embeddings; conservative cache also requires exact normalized text.
    v = Counter(re.findall(r"\w+", s.lower()))
    return {digest(k): n for k, n in v.items()}


def similarity(a, b):
    return sum(v * b.get(k, 0) for k, v in a.items()) / (
        math.sqrt(sum(x * x for x in a.values()) * sum(x * x for x in b.values())) or 1
    )
