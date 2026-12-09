import pytest

from jobscouter.sources import _fetch


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    # Records retry waits instead of sleeping.
    recorded: list[float] = []
    monkeypatch.setattr(_fetch, "sleep", recorded.append)
    return recorded
