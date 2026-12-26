import httpx
import pytest

from app.core import runtime
from tests.helpers import request


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("code", [400, 401, 403, 404, 429, 503])
def test_safe_provider_diagnostics(gateway, monkeypatch, stream, code):
    client, headers, _ = gateway

    async def reject(request, **kwargs):
        return httpx.Response(code, request=request, text="secret-upstream-content")

    monkeypatch.setattr(runtime.app.state.client, "send", reject)
    response = request(client, headers, tomato_eval_provider="groq", stream=stream)
    assert response.status_code == 503
    assert f"groq: HTTP {code}" in response.json()["detail"]
    assert "secret-upstream-content" not in response.text
    assert headers["Authorization"] not in response.text
