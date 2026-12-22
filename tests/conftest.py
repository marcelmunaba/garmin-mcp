import pytest

from garmin_mcp import imports


@pytest.fixture(autouse=True)
def no_real_exports(monkeypatch, tmp_path):
    """Tests must not pick up the real training log or any other app's export."""
    monkeypatch.setenv("GARMIN_MCP_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("HEVY_CSV", raising=False)
    monkeypatch.setattr(imports, "_loaded", {})
