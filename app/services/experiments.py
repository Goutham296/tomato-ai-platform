"""Opt-in, stable, per-team provider comparison."""

import hashlib
import os


def assign(team, body, names, pinned, override=None):
    if (
        pinned is not None
        or body.get("model", "auto") != "auto"
        or set(names) != {"groq", "gemini"}
    ):
        return None
    raw = str(override) if override is not None else os.getenv("AB_GEMINI_PERCENT", "")
    if not raw:
        return None
    if not raw.isascii() or not raw.isdigit() or len(raw) > 3 or int(raw) > 100:
        raise ValueError("AB_GEMINI_PERCENT must be 0 to 100")
    bucket = int(hashlib.sha256(team.encode()).hexdigest()[:12], 16) % 100
    arm = "gemini" if bucket < int(raw) else "groq"
    names.sort(key=lambda name: name != arm)
    return arm


def summary(rows):
    out = {}
    for name in ("groq", "gemini"):
        group = [r for r in rows if r.get("assigned") == name]
        n = len(group)
        if n:
            out[name] = dict(
                requests=n,
                errors=sum(r["error"] for r in group),
                fallbacks=sum(r["fallback"] for r in group),
                mean_ms=round(sum(r["latency_ms"] for r in group) / n, 2),
                estimated_inr=sum(r["inr"] for r in group),
            )
    return out
