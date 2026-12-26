"""Opt-in local embedding cache for single-turn, non-sensitive FAQ requests."""

import json
import os
import re
from functools import lru_cache


@lru_cache(maxsize=1)
def model():
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(
        os.environ["SEMANTIC_MODEL"], local_files_only=True, trust_remote_code=False
    )


def signature(body):
    messages = body.get("messages", [])
    if len(messages) != 1 or messages[0].get("role") != "user":
        return None
    text = messages[0].get("content")
    if (
        not isinstance(text, str)
        or len(text) > 500
        or re.search(
            r"\d|\b(my|mine|account|order|refund|password|not|never|without)\b",
            text,
            re.I,
        )
    ):
        return None
    # Only explicitly marked public FAQ requests are eligible for approximate reuse.
    if not text.startswith("Public FAQ: "):
        return None
    return json.dumps(
        {
            k: v
            for k, v in body.items()
            if k not in ("messages", "stream", "stream_options")
        },
        sort_keys=True,
    ), text


def vector(text):
    if not os.getenv("SEMANTIC_MODEL"):
        return concept_vector(text)
    return model().encode(text, normalize_embeddings=True).tolist()


def score(a, b):
    if isinstance(a, dict):
        return sum(x * b.get(k, 0) for k, x in a.items())
    return sum(x * y for x, y in zip(a, b))


# Small transparent word embeddings from a domain-specific synonym corpus.
# Unrecognized terms retain their own coordinate. No model downloads.
GROUPS = [
    "delivery shipping shipment",
    "fee fees charges cost costs price pricing",
    "describe explain",
    "time times duration",
    "payment payments",
    "methods options",
    "returns return",
    "policies policy",
    "hours timings",
    "contact reach",
    "support helpdesk",
    "available supported",
]


def concept_vector(text):
    from collections import Counter
    from math import sqrt

    aliases = {word: group.split()[0] for group in GROUPS for word in group.split()}
    words = re.findall(r"\w+", text.removeprefix("Public FAQ: ").casefold())
    counts = Counter(aliases.get(w, w) for w in words)
    norm = sqrt(sum(c * c for c in counts.values())) or 1
    return {k: v / norm for k, v in counts.items()}
