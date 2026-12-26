import pytest
import os


@pytest.fixture(autouse=True)
def isolate_tests(monkeypatch):
    for name in list(os.environ):
        if name.lower() in ("http_proxy", "https_proxy", "all_proxy"):
            monkeypatch.delenv(name)
    import app

    monkeypatch.setattr(
        app, "PROVIDERS", {n: (None, *v[1:]) for n, v in app.PROVIDERS.items()}
    )
