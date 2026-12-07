import dataclasses
import json

import pytest

from jobscouter.posting import Posting
from jobscouter.state import State, StateError

TODAY = "2026-12-07"


def posting(n=1, title="Data Analyst") -> Posting:
    return Posting(
        source="greenhouse",
        source_id=str(n),
        company="Example Co",
        title=title,
        url=f"https://example.com/jobs/{n}",
        location="Remote, US",
        remote=True,
        description="",
    )


def write(dir_, name, data):
    (dir_ / name).write_text(json.dumps(data), encoding="utf-8")


def test_missing_state_dir_loads_empty(tmp_path):
    state = State.load(tmp_path / "state")
    assert (state.seen, state.decisions, state.attention, state.processed_issues) == (
        {},
        {},
        [],
        [],
    )


def test_round_trip(tmp_path):
    state = State.load(tmp_path)
    state.mark_seen([posting(1)], TODAY)
    state.record("greenhouse:1", {"applied"}, TODAY, issue=7)
    state.processed_issues.append(7)
    state.save(tmp_path)
    again = State.load(tmp_path)
    assert again.seen == state.seen
    assert again.decisions == state.decisions
    assert again.processed_issues == [7]


def test_saved_files_are_stable_and_readable(tmp_path):
    state = State.load(tmp_path)
    state.mark_seen([posting(2), posting(1)], TODAY)
    state.save(tmp_path)
    text = (tmp_path / "seen.json").read_text(encoding="utf-8")
    assert text.endswith("\n")
    assert text.index('"greenhouse:1"') < text.index('"greenhouse:2"')
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("seen.json", "{not json", "seen.json: not valid JSON"),
        ("seen.json", "[]", "seen.json: must be an object"),
        ("seen.json", '{"greenhouse:1": "2026-12-07"}', "seen.json: greenhouse:1"),
        (
            "decisions.json",
            '{"greenhouse:1": {"decision": "maybe"}}',
            "decisions.json: greenhouse:1",
        ),
        ("decisions.json", '{"greenhouse:1": "applied"}', "decisions.json: greenhouse:1"),
        ("attention.json", '{"a": 1}', "attention.json: must be a list"),
        ("issues.json", '{"processed": ["7"]}', "issues.json: processed"),
    ],
)
def test_broken_state_stops_the_run(tmp_path, name, content, message):
    (tmp_path / name).write_text(content, encoding="utf-8")
    with pytest.raises(StateError, match=message):
        State.load(tmp_path)


def test_hand_edited_extra_fields_are_preserved(tmp_path):
    write(
        tmp_path,
        "decisions.json",
        {"greenhouse:1": {"decision": "applied", "note": "phone screen"}},
    )
    state = State.load(tmp_path)
    state.save(tmp_path)
    saved = json.loads((tmp_path / "decisions.json").read_text(encoding="utf-8"))
    assert saved["greenhouse:1"]["note"] == "phone screen"


def test_known_uids_cover_seen_and_decisions(tmp_path):
    write(tmp_path, "decisions.json", {"lever:x": {"decision": "skipped"}})
    state = State.load(tmp_path)
    state.mark_seen([posting(1)], TODAY)
    assert state.known_uids() == {"greenhouse:1", "lever:x"}


def test_mark_seen_keeps_first_seen_date(tmp_path):
    state = State.load(tmp_path)
    state.mark_seen([posting(1)], "2026-12-01")
    state.mark_seen([posting(1, title="Renamed")], TODAY)
    assert state.seen["greenhouse:1"]["first_seen"] == "2026-12-01"
    assert state.seen["greenhouse:1"]["title"] == "Data Analyst"


def test_mark_seen_records_posted_and_last_seen(tmp_path):
    state = State.load(tmp_path)
    state.mark_seen([dataclasses.replace(posting(1), posted="2026-11-30")], TODAY)
    entry = state.seen["greenhouse:1"]
    assert (entry["posted"], entry["last_seen"]) == ("2026-11-30", TODAY)


def test_touch_updates_last_seen_for_known_postings_only(tmp_path):
    state = State.load(tmp_path)
    state.mark_seen([posting(1)], "2026-12-01")
    state.touch([posting(1), posting(2)], TODAY)
    assert state.seen["greenhouse:1"]["first_seen"] == "2026-12-01"
    assert state.seen["greenhouse:1"]["last_seen"] == TODAY
    assert "greenhouse:2" not in state.seen


def test_touch_fills_last_seen_on_older_entries(tmp_path):
    write(tmp_path, "seen.json", {"greenhouse:1": {"first_seen": "2026-11-01", "title": "x"}})
    state = State.load(tmp_path)
    state.touch([posting(1)], TODAY)
    assert state.seen["greenhouse:1"]["last_seen"] == TODAY


def test_record_does_not_copy_tracking_dates(tmp_path):
    state = State.load(tmp_path)
    state.mark_seen([dataclasses.replace(posting(1), posted="2026-11-30")], TODAY)
    state.record("greenhouse:1", {"applied"}, TODAY, issue=3)
    decision = state.decisions["greenhouse:1"]
    assert decision["posted"] == "2026-11-30"
    assert "last_seen" not in decision
    assert "first_seen" not in decision


def test_record_copies_posting_details_for_later_analysis(tmp_path):
    state = State.load(tmp_path)
    state.mark_seen([posting(1)], TODAY)
    assert state.record("greenhouse:1", {"skipped"}, TODAY, issue=3) is None
    assert state.decisions["greenhouse:1"] == {
        "decision": "skipped",
        "decided_on": TODAY,
        "issue": 3,
        "posted": "",
        "title": "Data Analyst",
        "company": "Example Co",
        "url": "https://example.com/jobs/1",
    }


def test_record_same_decision_again_is_a_no_op(tmp_path):
    state = State.load(tmp_path)
    state.mark_seen([posting(1)], TODAY)
    state.record("greenhouse:1", {"applied"}, "2026-12-01", issue=3)
    assert state.record("greenhouse:1", {"applied"}, TODAY, issue=4) is None
    assert state.decisions["greenhouse:1"]["decided_on"] == "2026-12-01"
    assert state.attention == []


def test_conflicting_decision_is_never_overwritten_and_is_flagged(tmp_path):
    write(
        tmp_path,
        "decisions.json",
        {"greenhouse:1": {"decision": "applied", "title": "Data Analyst"}},
    )
    state = State.load(tmp_path)
    note = state.record("greenhouse:1", {"skipped"}, TODAY, issue=4)
    assert state.decisions["greenhouse:1"]["decision"] == "applied"
    assert note in state.attention
    assert note["uid"] == "greenhouse:1"
    assert "kept 'applied'" in note["message"]


def test_both_boxes_ticked_records_nothing_and_is_flagged(tmp_path):
    state = State.load(tmp_path)
    state.mark_seen([posting(1)], TODAY)
    note = state.record("greenhouse:1", {"applied", "skipped"}, TODAY, issue=4)
    assert "greenhouse:1" not in state.decisions
    assert "both" in note["message"]
    assert note["title"] == "Data Analyst"


def test_unknown_uid_is_recorded_without_details(tmp_path):
    state = State.load(tmp_path)
    state.record("greenhouse:99", {"applied"}, TODAY, issue=4)
    assert state.decisions["greenhouse:99"]["decision"] == "applied"
    assert "title" not in state.decisions["greenhouse:99"]


def test_invalid_decision_value_is_rejected(tmp_path):
    state = State.load(tmp_path)
    with pytest.raises(ValueError):
        state.record("greenhouse:1", {"maybe"}, TODAY, issue=4)
