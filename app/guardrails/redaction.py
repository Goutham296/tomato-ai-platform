from app.guardrails.stream_redaction import redact


def clean(v):
    if isinstance(v, str):
        return redact(v)
    if isinstance(v, list):
        return [clean(x) for x in v]
    if isinstance(v, dict):
        return {k: clean(x) for k, x in v.items()}
    return v
