from pathlib import Path

import pytest

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path, monkeypatch):
    """No test touches the real cache, config or data directories."""
    monkeypatch.setenv("GEOSINT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("GEOSINT_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("GEOSINT_DATA_DIR", str(tmp_path / "data"))
    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GROQ_API_KEY", "MISTRAL_API_KEY",
              "OPENROUTER_API_KEY", "OLLAMA_HOST", "GEOSINT_SENSITIVE"):
        monkeypatch.delenv(k, raising=False)
    from geosint import refdata
    from geosint.clues import providers

    refdata.clear()
    providers.forget_ollama()
    yield
    refdata.clear()


@pytest.fixture
def fix():
    return FIX
