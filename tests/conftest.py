import pytest

from jobscouter.sources import _fetch, workday


@pytest.fixture(autouse=True)
def plain_workday_identity(monkeypatch):
    monkeypatch.setattr(workday, "USER_AGENT", None)


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    # Records retry waits instead of sleeping.
    recorded: list[float] = []
    monkeypatch.setattr(_fetch, "sleep", recorded.append)
    return recorded
