import pytest

from garmin import plan


@pytest.fixture(autouse=True)
def _isolated_plan(tmp_path, monkeypatch):
    """Never read or write the real winter_plan.json during tests."""
    monkeypatch.setattr(plan, "PLAN_FILE", tmp_path / "winter_plan.json")
