import dataclasses
import sqlite3
from contextlib import closing

import pytest

from jobscouter.posting import Pay, PayInterval, Posting
from jobscouter.store import PostingStore, StoreError

BOARD_A = "greenhouse:board-a"
BOARD_B = "greenhouse:board-b"


def posting(n=1, title="Data Analyst", **kw) -> Posting:
    fields = {
        "source": "greenhouse",
        "source_id": str(n),
        "company": "Example Co",
        "title": title,
        "url": f"https://example.com/jobs/{n}",
        "location": "Remote, US",
        "remote": True,
        "description": "Pay is great.",
    }
    fields.update(kw)
    return Posting(**fields)


def save(path, fetched, today, read_only=False):
    with closing(PostingStore.open(path, read_only=read_only)) as store:
        gone = store.save_fetch(fetched, today)
        return gone, store.active()


def rows(path):
    with closing(sqlite3.connect(path)) as conn:
        query = "SELECT uid, first_seen, last_seen, changed, gone_since FROM postings ORDER BY uid"
        return {r[0]: r[1:] for r in conn.execute(query)}


def test_new_store_is_created_on_first_save(tmp_path):
    path = tmp_path / "state" / "postings.db"
    save(path, {BOARD_A: [posting(1)]}, "2026-12-07")
    assert rows(path) == {"greenhouse:1": ("2026-12-07", "2026-12-07", "2026-12-07", None)}


def test_opening_a_missing_store_writes_nothing(tmp_path):
    path = tmp_path / "state" / "postings.db"
    PostingStore.open(path).close()
    assert not path.parent.exists()


def test_posting_round_trips_with_pay(tmp_path):
    pay = Pay(min=100000, max=120000, currency="USD", interval=PayInterval.YEAR, label="Zone A")
    original = posting(1, pay=(pay,), country="US", posted="2026-12-01", remote=None)
    _, active = save(tmp_path / "postings.db", {BOARD_A: [original]}, "2026-12-07")
    assert active == [original]


def test_later_fetch_moves_last_seen_and_keeps_first_seen(tmp_path):
    path = tmp_path / "postings.db"
    save(path, {BOARD_A: [posting(1)]}, "2026-12-07")
    save(path, {BOARD_A: [posting(1)]}, "2026-12-08")
    assert rows(path)["greenhouse:1"] == ("2026-12-07", "2026-12-08", "2026-12-07", None)


def test_changed_content_replaces_the_posting(tmp_path):
    path = tmp_path / "postings.db"
    save(path, {BOARD_A: [posting(1)]}, "2026-12-07")
    _, active = save(path, {BOARD_A: [posting(1, title="Senior Data Analyst")]}, "2026-12-08")
    assert [p.title for p in active] == ["Senior Data Analyst"]
    assert rows(path)["greenhouse:1"][2] == "2026-12-08"


def test_posting_missing_from_a_working_board_is_gone(tmp_path):
    path = tmp_path / "postings.db"
    save(path, {BOARD_A: [posting(1), posting(2)]}, "2026-12-07")
    gone, active = save(path, {BOARD_A: [posting(1)]}, "2026-12-08")
    assert [p.uid for p in gone] == ["greenhouse:2"]
    assert [p.uid for p in active] == ["greenhouse:1"]
    assert rows(path)["greenhouse:2"] == ("2026-12-07", "2026-12-07", "2026-12-07", "2026-12-08")


def test_gone_is_reported_once(tmp_path):
    path = tmp_path / "postings.db"
    save(path, {BOARD_A: [posting(1), posting(2)]}, "2026-12-07")
    save(path, {BOARD_A: [posting(1)]}, "2026-12-08")
    gone, _ = save(path, {BOARD_A: [posting(1)]}, "2026-12-09")
    assert gone == []
    assert rows(path)["greenhouse:2"][3] == "2026-12-08"


def test_board_not_fetched_changes_none_of_its_postings(tmp_path):
    path = tmp_path / "postings.db"
    save(path, {BOARD_A: [posting(1)], BOARD_B: [posting(2)]}, "2026-12-07")
    gone, active = save(path, {BOARD_A: [posting(1)]}, "2026-12-08")
    assert gone == []
    assert {p.uid for p in active} == {"greenhouse:1", "greenhouse:2"}
    assert rows(path)["greenhouse:2"] == ("2026-12-07", "2026-12-07", "2026-12-07", None)


def test_posting_that_comes_back_is_active_again(tmp_path):
    path = tmp_path / "postings.db"
    save(path, {BOARD_A: [posting(1)]}, "2026-12-07")
    save(path, {BOARD_A: []}, "2026-12-08")
    _, active = save(path, {BOARD_A: [posting(1)]}, "2026-12-09")
    assert [p.uid for p in active] == ["greenhouse:1"]
    assert rows(path)["greenhouse:1"] == ("2026-12-07", "2026-12-09", "2026-12-07", None)


def test_rejected_postings_are_stored_too(tmp_path):
    path = tmp_path / "postings.db"
    save(path, {BOARD_A: [posting(n) for n in range(1, 4)]}, "2026-12-07")
    assert len(rows(path)) == 3


def test_read_only_store_never_writes(tmp_path):
    path = tmp_path / "postings.db"
    save(path, {BOARD_A: [posting(1)]}, "2026-12-07")
    before = path.read_bytes()
    gone, active = save(path, {BOARD_A: [posting(2)]}, "2026-12-08", read_only=True)
    assert [p.uid for p in gone] == ["greenhouse:1"]
    assert [p.uid for p in active] == ["greenhouse:2"]
    assert path.read_bytes() == before


def test_read_only_store_without_a_file_writes_nothing(tmp_path):
    path = tmp_path / "state" / "postings.db"
    _, active = save(path, {BOARD_A: [posting(1)]}, "2026-12-07", read_only=True)
    assert [p.uid for p in active] == ["greenhouse:1"]
    assert not path.parent.exists()


def test_file_that_is_not_a_database_stops_the_run(tmp_path):
    path = tmp_path / "postings.db"
    path.write_text("not a database, just some text " * 20, encoding="utf-8")
    with pytest.raises(StoreError, match="postings.db"):
        PostingStore.open(path)


def test_store_from_a_newer_version_stops_the_run(tmp_path):
    path = tmp_path / "postings.db"
    save(path, {BOARD_A: [posting(1)]}, "2026-12-07")
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA user_version = 99")
    with pytest.raises(StoreError, match="version"):
        PostingStore.open(path)


def test_unreadable_row_is_skipped_and_reported(tmp_path):
    path = tmp_path / "postings.db"
    save(path, {BOARD_A: [posting(1), posting(2)]}, "2026-12-07")
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("UPDATE postings SET data = '{oops' WHERE uid = 'greenhouse:2'")
    with closing(PostingStore.open(path)) as store:
        assert [p.uid for p in store.active()] == ["greenhouse:1"]
        assert any("greenhouse:2" in problem for problem in store.problems)


def test_failed_save_keeps_the_previous_state(tmp_path):
    path = tmp_path / "postings.db"
    save(path, {BOARD_A: [posting(1)]}, "2026-12-07")
    broken = dataclasses.replace(posting(2))
    object.__setattr__(broken, "pay", (object(),))
    with closing(PostingStore.open(path)) as store, pytest.raises(TypeError):
        store.save_fetch({BOARD_A: [posting(3), broken]}, "2026-12-08")
    assert set(rows(path)) == {"greenhouse:1"}
    assert rows(path)["greenhouse:1"][1] == "2026-12-07"


def test_records_include_dates_and_gone_postings(tmp_path):
    path = tmp_path / "postings.db"
    save(path, {BOARD_A: [posting(1), posting(2)]}, "2026-12-07")
    save(path, {BOARD_A: [posting(1)]}, "2026-12-08")
    with closing(PostingStore.open(path, read_only=True)) as store:
        records = {r.posting.uid: r for r in store.records()}
    assert records["greenhouse:1"].first_seen == "2026-12-07"
    assert records["greenhouse:1"].gone_since is None
    assert records["greenhouse:2"].gone_since == "2026-12-08"


def test_get_finds_one_posting(tmp_path):
    path = tmp_path / "postings.db"
    save(path, {BOARD_A: [posting(1)]}, "2026-12-07")
    with closing(PostingStore.open(path, read_only=True)) as store:
        assert store.get("greenhouse:1") == posting(1)
        assert store.get("greenhouse:9") is None
