import pytest

from garmin import plan
from garmin.sync import connect


@pytest.fixture(autouse=True)
def _isolated_plan(tmp_path, monkeypatch):
    """Never read or write the real winter_plan.json during tests."""
    monkeypatch.setattr(plan, "PLAN_FILE", tmp_path / "winter_plan.json")


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    monkeypatch.setenv("STRIDE_DB", str(tmp_path / "s.db"))
    monkeypatch.setenv("FLASK_SECRET_KEY", "test")
    import importlib, app as stride
    importlib.reload(stride)
    monkeypatch.setattr(stride, "_TOKENS_PATH", str(tmp_path / "tokens.json"))
    monkeypatch.setattr(plan, "EXTRA_PLANNED", None)   # the reload pointed it at Runna again
    connect(tmp_path / "s.db").close()
    return stride, stride.app.test_client()


@pytest.fixture(autouse=True)
def _no_runna_hook(monkeypatch):
    """week_status never reaches out to Google during tests."""
    monkeypatch.setattr(plan, "EXTRA_PLANNED", None)
