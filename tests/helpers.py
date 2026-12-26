def request(c, h, **kw):
    return c.post(
        "/v1/chat/completions",
        headers=h,
        json={
            "model": "unknown",
            "messages": [{"role": "user", "content": "hi"}],
            **kw,
        },
    )
