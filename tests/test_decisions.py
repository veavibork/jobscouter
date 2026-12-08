import csv
import io

import pytest

from jobscouter.aipass import Verdict
from jobscouter.decisions import (
    ACTIONS,
    Decisions,
    DecisionsError,
    gaps_cell,
    split_gaps,
)
from jobscouter.posting import Posting

TODAY = "2026-12-07"
HEADER = "uid,action,title,company,url,shown,notes\n"
NEW_HEADER = "uid,action,title,company,url,shown,updated,ai_label,ai_gaps,ai_reason,notes"


def posting(n=1, title="Data Analyst", company="Example Co") -> Posting:
    return Posting(
        source="greenhouse",
        source_id=str(n),
        company=company,
        title=title,
        url=f"https://example.com/jobs/{n}",
        location="Remote, US",
        remote=True,
        description="",
    )


def write(path, text):
    path.write_bytes(text.encode("utf-8"))


def read_rows(path):
    return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"))))


# Reading


def test_missing_file_has_no_decisions(tmp_path):
    decisions = Decisions.load(tmp_path / "decisions.csv")
    assert decisions.known() == set()
    assert decisions.problems == []


def test_every_action_is_accepted(tmp_path):
    path = tmp_path / "decisions.csv"
    body = "".join(f"greenhouse:{i},{a},,,,,\n" for i, a in enumerate(ACTIONS))
    write(path, HEADER + body)
    decisions = Decisions.load(path)
    assert decisions.problems == []
    assert [decisions.action(f"greenhouse:{i}") for i in range(len(ACTIONS))] == list(ACTIONS)


def test_action_ignores_case_and_spaces(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, HEADER + "greenhouse:1,  Will Apply ,,,,,\n")
    assert Decisions.load(path).action("greenhouse:1") == "will apply"


def test_columns_can_be_in_any_order(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, "notes,action,uid\nhi,skipped,greenhouse:1\n")
    assert Decisions.load(path).action("greenhouse:1") == "skipped"


def test_a_byte_order_mark_is_ignored(tmp_path):
    path = tmp_path / "decisions.csv"
    path.write_bytes(b"\xef\xbb\xbf" + (HEADER + "greenhouse:1,open,,,,,\n").encode("utf-8"))
    assert Decisions.load(path).known() == {"greenhouse:1"}


@pytest.mark.parametrize("action", ["skiped", "", "maybe"])
def test_bad_action_is_skipped_with_a_warning(tmp_path, action):
    path = tmp_path / "decisions.csv"
    write(path, HEADER + "greenhouse:1,open,,,,,\n" + f"greenhouse:2,{action},,,,,\n")
    decisions = Decisions.load(path)
    assert decisions.known() == {"greenhouse:1", "greenhouse:2"}
    assert decisions.action("greenhouse:2") is None
    assert len(decisions.problems) == 1
    assert "line 3" in decisions.problems[0]


def test_duplicate_uid_names_both_lines(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, HEADER + "greenhouse:1,open,,,,,\n" + "greenhouse:1,skipped,,,,,\n")
    decisions = Decisions.load(path)
    assert decisions.known() == {"greenhouse:1"}
    assert len(decisions.problems) == 1
    assert "lines 2 and 3" in decisions.problems[0]


def test_blank_uid_is_ignored_with_a_warning(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, HEADER + " ,skipped,,,,,\n")
    decisions = Decisions.load(path)
    assert decisions.known() == set()
    assert "line 2" in decisions.problems[0]


def test_blank_lines_are_ignored(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, HEADER + "greenhouse:1,open,,,,,\n\n")
    assert Decisions.load(path).problems == []


@pytest.mark.parametrize("header", ["action,title\n", "uid,title\n", "\n"])
def test_missing_required_column_stops_the_run(tmp_path, header):
    path = tmp_path / "decisions.csv"
    write(path, header + "x,y\n")
    with pytest.raises(DecisionsError, match="decisions.csv"):
        Decisions.load(path)


@pytest.mark.parametrize(
    "content",
    [
        (HEADER + 'greenhouse:1,"open\n').encode("utf-8"),
        b"uid,action\n\xff\xfe,open\n",
    ],
)
def test_unreadable_file_stops_the_run(tmp_path, content):
    path = tmp_path / "decisions.csv"
    path.write_bytes(content)
    with pytest.raises(DecisionsError, match="decisions.csv"):
        Decisions.load(path)


# Watching for postings that leave their board


@pytest.mark.parametrize(
    ("action", "watched"),
    [
        ("will apply", True),
        ("have applied", True),
        ("interviewing", True),
        ("oops", True),
        ("open", False),
        ("skipped", False),
        ("was rejected", False),
        ("closed", False),
    ],
)
def test_watched_actions(tmp_path, action, watched):
    path = tmp_path / "decisions.csv"
    write(path, HEADER + f"greenhouse:1,{action},,,,,\n")
    assert Decisions.load(path).watched("greenhouse:1") is watched


def test_posting_without_a_row_is_not_watched(tmp_path):
    assert Decisions.load(tmp_path / "decisions.csv").watched("greenhouse:1") is False


# Appending


def test_append_creates_the_file_with_a_header(tmp_path):
    path = tmp_path / "decisions.csv"
    Decisions.load(path).append([posting(1)], TODAY)
    assert read_rows(path) == [
        {
            "uid": "greenhouse:1",
            "action": "open",
            "title": "Data Analyst",
            "company": "Example Co",
            "url": "https://example.com/jobs/1",
            "shown": TODAY,
            "updated": "",
            "ai_label": "",
            "ai_gaps": "",
            "ai_reason": "",
            "notes": "",
        }
    ]
    assert path.read_text(encoding="utf-8").startswith(NEW_HEADER + "\n")


def test_append_writes_ai_labels(tmp_path):
    path = tmp_path / "decisions.csv"
    verdicts = {"greenhouse:1": Verdict("probably skip", "=Sales role")}
    Decisions.load(path).append([posting(1), posting(2)], TODAY, verdicts)
    first, second = read_rows(path)
    assert (first["ai_label"], first["ai_reason"]) == ("probably skip", "'=Sales role")
    assert (second["ai_label"], second["ai_reason"]) == ("", "")


def test_append_writes_gaps_joined_by_semicolons(tmp_path):
    path = tmp_path / "decisions.csv"
    verdicts = {
        "greenhouse:1": Verdict("maybe", "x", ("AWS required", "LWC")),
        "greenhouse:2": Verdict("maybe", "x", ("=SUM", "b")),
    }
    Decisions.load(path).append([posting(1), posting(2), posting(3)], TODAY, verdicts)
    assert [r["ai_gaps"] for r in read_rows(path)] == ["AWS required; LWC", "'=SUM; b", ""]


def test_gaps_cell_round_trips():
    assert split_gaps(gaps_cell(("AWS required", "LWC"))) == ["AWS required", "LWC"]
    assert split_gaps("") == []
    assert split_gaps(" a ;; b; ") == ["a", "b"]


def test_ai_labels_are_dropped_when_the_users_file_has_no_such_columns(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, HEADER)
    verdicts = {"greenhouse:1": Verdict("maybe", "x")}
    Decisions.load(path).append([posting(1)], TODAY, verdicts)
    assert path.read_text(encoding="utf-8").startswith(HEADER)
    assert "ai_label" not in read_rows(path)[0]


def test_append_keeps_existing_bytes_exactly(tmp_path):
    path = tmp_path / "decisions.csv"
    original = HEADER + 'greenhouse:9,  Have Applied ,"Hand, edited",,,,  my note \n'
    write(path, original)
    decisions = Decisions.load(path)
    decisions.append([posting(1)], TODAY)
    assert path.read_text(encoding="utf-8").startswith(original)
    assert [r["uid"] for r in read_rows(path)] == ["greenhouse:9", "greenhouse:1"]


def test_append_adds_a_line_break_when_the_file_lacks_one(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, HEADER + "greenhouse:9,skipped,,,,,")
    Decisions.load(path).append([posting(1)], TODAY)
    assert [r["uid"] for r in read_rows(path)] == ["greenhouse:9", "greenhouse:1"]


def test_append_keeps_windows_line_endings(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, HEADER.replace("\n", "\r\n") + "greenhouse:9,skipped,,,,,\r\n")
    Decisions.load(path).append([posting(1)], TODAY)
    assert b"\n" not in path.read_bytes().replace(b"\r\n", b"")


def test_append_follows_the_users_columns(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, "action,uid,my rating\nskipped,greenhouse:9,5\n")
    Decisions.load(path).append([posting(1)], TODAY)
    assert read_rows(path)[1] == {"action": "open", "uid": "greenhouse:1", "my rating": ""}


def test_append_with_nothing_new_leaves_the_file_alone(tmp_path):
    path = tmp_path / "decisions.csv"
    Decisions.load(path).append([], TODAY)
    assert not path.exists()


def test_append_marks_the_postings_known(tmp_path):
    path = tmp_path / "decisions.csv"
    decisions = Decisions.load(path)
    decisions.append([posting(1)], TODAY)
    assert decisions.known() == {"greenhouse:1"}


def test_appended_cells_cannot_run_as_formulas(tmp_path):
    path = tmp_path / "decisions.csv"
    Decisions.load(path).append([posting(1, title='=HYPERLINK("x")', company="+cmd")], TODAY)
    row = read_rows(path)[0]
    assert row["title"].startswith("'=")
    assert row["company"] == "'+cmd"


def test_unwritable_file_raises_a_clear_error(tmp_path, monkeypatch):
    path = tmp_path / "decisions.csv"
    write(path, HEADER)
    decisions = Decisions.load(path)

    def locked(*_args):
        raise PermissionError("in use")

    monkeypatch.setattr("jobscouter.decisions.os.replace", locked)
    with pytest.raises(DecisionsError, match="close it"):
        decisions.append([posting(1)], TODAY)
    assert path.read_text(encoding="utf-8") == HEADER
    assert list(tmp_path.iterdir()) == [path]


def test_rows_keep_the_users_cells(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, HEADER + "greenhouse:1, Will Apply ,Analyst,Co,https://x.example/1,2026-12-01,hi\n")
    row = Decisions.load(path).row("greenhouse:1")
    assert row["title"] == "Analyst"
    assert row["shown"] == "2026-12-01"
    assert Decisions.load(path).row("greenhouse:9") is None


def test_rows_keep_file_order(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, HEADER + "greenhouse:2,open,,,,,\ngreenhouse:1,open,,,,,\n")
    assert list(Decisions.load(path).actions) == ["greenhouse:2", "greenhouse:1"]


# Changing an action (viewer buttons)

FILE = (
    HEADER
    + "greenhouse:1,open,Analyst,Co,https://x.example/1,2026-12-01,\n"
    + "\n"
    + 'greenhouse:2,  Will Apply ,"Two\nline title",Co,https://x.example/2,2026-12-01,"my, note"\n'
    + "greenhouse:3,skipped,Engineer,Co,https://x.example/3,2026-12-01,\n"
)


def changed_lines(before: str, after: str) -> list[tuple[str, str]]:
    old, new = before.split("\n"), after.split("\n")
    assert len(old) == len(new)
    return [(a, b) for a, b in zip(old, new, strict=True) if a != b]


def test_set_action_changes_only_that_row(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, FILE)
    Decisions.load(path).set_action("greenhouse:3", "have applied")
    after = path.read_text(encoding="utf-8")
    assert changed_lines(FILE, after) == [
        (
            "greenhouse:3,skipped,Engineer,Co,https://x.example/3,2026-12-01,",
            "greenhouse:3,have applied,Engineer,Co,https://x.example/3,2026-12-01,",
        )
    ]
    assert Decisions.load(path).action("greenhouse:3") == "have applied"


def test_set_action_on_a_multi_line_row_keeps_its_cells(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, FILE)
    Decisions.load(path).set_action("greenhouse:2", "interviewing")
    row = Decisions.load(path).row("greenhouse:2")
    assert row["action"] == "interviewing"
    assert row["title"] == "Two\nline title"
    assert row["notes"] == "my, note"
    after = path.read_text(encoding="utf-8")
    assert after.startswith(FILE.split("greenhouse:2")[0])
    assert after.endswith("greenhouse:3,skipped,Engineer,Co,https://x.example/3,2026-12-01,\n")


def test_set_action_keeps_blank_lines_bom_and_windows_endings(tmp_path):
    path = tmp_path / "decisions.csv"
    original = b"\xef\xbb\xbf" + FILE.replace("\n", "\r\n").encode("utf-8")
    path.write_bytes(original)
    Decisions.load(path).set_action("greenhouse:1", "skipped")
    after = path.read_bytes()
    assert after.startswith(b"\xef\xbb\xbf")
    assert after == original.replace(b"greenhouse:1,open,", b"greenhouse:1,skipped,")


def test_set_action_fills_a_short_row(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, "uid,notes,action\ngreenhouse:1\n")
    Decisions.load(path).set_action("greenhouse:1", "skipped")
    assert path.read_text(encoding="utf-8") == "uid,notes,action\ngreenhouse:1,,skipped\n"


def test_set_action_can_fix_an_unrecognized_action(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, HEADER + "greenhouse:1,skiped,,,,,\n")
    Decisions.load(path).set_action("greenhouse:1", "skipped")
    decisions = Decisions.load(path)
    assert decisions.action("greenhouse:1") == "skipped"
    assert decisions.problems == []


def test_set_action_changes_the_first_of_duplicate_rows(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, HEADER + "greenhouse:1,open,,,,,\ngreenhouse:1,open,,,,,\n")
    Decisions.load(path).set_action("greenhouse:1", "skipped")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[1:] == ["greenhouse:1,skipped,,,,,", "greenhouse:1,open,,,,,"]


@pytest.mark.parametrize(
    ("uid", "action", "error"),
    [
        ("greenhouse:9", "skipped", KeyError),
        ("greenhouse:1", "maybe", ValueError),
        ("greenhouse:1", "", ValueError),
    ],
)
def test_set_action_rejects_unknown_rows_and_actions(tmp_path, uid, action, error):
    path = tmp_path / "decisions.csv"
    write(path, FILE)
    with pytest.raises(error):
        Decisions.load(path).set_action(uid, action)
    assert path.read_text(encoding="utf-8") == FILE


def test_version_follows_the_file_bytes(tmp_path):
    path = tmp_path / "decisions.csv"
    assert Decisions.load(path).version == ""
    write(path, FILE)
    first = Decisions.load(path).version
    assert len(first) == 64
    Decisions.load(path).set_action("greenhouse:1", "skipped")
    assert Decisions.load(path).version not in ("", first)


def test_append_keeps_a_change_made_after_loading(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, FILE)
    run = Decisions.load(path)
    Decisions.load(path).set_action("greenhouse:1", "have applied")
    run.append([posting(4), posting(1)], TODAY)
    decisions = Decisions.load(path)
    assert decisions.action("greenhouse:1") == "have applied"
    assert decisions.action("greenhouse:4") == "open"
    assert len(decisions.known()) == 4


def test_version_is_set_once_append_creates_the_file(tmp_path):
    path = tmp_path / "decisions.csv"
    decisions = Decisions.load(path)
    decisions.append([posting(1)], TODAY)
    assert decisions.version == Decisions.load(path).version != ""


# Review statuses and updating several cells


def test_review_statuses_are_actions():
    assert ACTIONS.index("review me") < ACTIONS.index("reviewed") < ACTIONS.index("will apply")


def test_marked_for_review_lists_only_review_me_rows(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, HEADER + "gh:1,review me,,,,,\ngh:2,open,,,,,\ngh:3, Review Me ,,,,,\n")
    assert Decisions.load(path).marked_for_review() == ["gh:1", "gh:3"]


ROW_1 = "greenhouse:1,{},Analyst,Co,https://x.example/1,2026-12-01,{},my note"
ROW_2 = "greenhouse:2,open,Engineer,Co,https://x.example/2,2026-12-01,{},"
AI_FILE = (
    "uid,action,title,company,url,shown,ai_label,ai_reason,notes\n"
    "greenhouse:1,review me,Analyst,Co,https://x.example/1,2026-12-01,,,my note\n"
    "\n"
    "greenhouse:2,open,Engineer,Co,https://x.example/2,2026-12-01,,,\n"
)


def test_update_changes_several_rows_and_cells_in_one_write(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, AI_FILE)
    Decisions.load(path).update(
        {
            "greenhouse:1": {"action": "reviewed", "ai_label": "maybe", "ai_reason": "Unclear."},
            "greenhouse:2": {"ai_label": "good fit", "ai_reason": "Says, hands-on."},
        }
    )
    after = path.read_text(encoding="utf-8")
    assert changed_lines(AI_FILE, after) == [
        (ROW_1.format("review me", ","), ROW_1.format("reviewed", "maybe,Unclear.")),
        (ROW_2.format(","), ROW_2.format('good fit,"Says, hands-on."')),
    ]
    decisions = Decisions.load(path)
    assert decisions.action("greenhouse:1") == "reviewed"
    assert decisions.row("greenhouse:2")["ai_label"] == "good fit"


def test_update_refuses_a_column_the_file_lacks(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, FILE)
    decisions = Decisions.load(path)
    assert not decisions.has_columns("ai_label", "ai_reason")
    with pytest.raises(ValueError):
        decisions.update({"greenhouse:1": {"ai_label": "maybe"}})
    assert path.read_text(encoding="utf-8") == FILE


def test_update_with_an_unknown_row_changes_nothing(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, AI_FILE)
    with pytest.raises(KeyError):
        Decisions.load(path).update(
            {"greenhouse:1": {"action": "reviewed"}, "greenhouse:9": {"action": "reviewed"}}
        )
    assert path.read_text(encoding="utf-8") == AI_FILE


def test_refresh_picks_up_changes_made_elsewhere(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, AI_FILE)
    decisions = Decisions.load(path)
    Decisions.load(path).set_action("greenhouse:1", "skipped")
    decisions.refresh()
    assert decisions.action("greenhouse:1") == "skipped"
    assert decisions.marked_for_review() == []


# The updated column


def test_changing_an_action_records_the_date(tmp_path):
    path = tmp_path / "decisions.csv"
    Decisions.load(path).append([posting(1), posting(2)], "2026-12-01")
    decisions = Decisions.load(path)
    decisions.update({"greenhouse:1": {"action": "have applied"}}, today=TODAY)
    rows = {r["uid"]: r for r in read_rows(path)}
    assert rows["greenhouse:1"]["updated"] == TODAY
    assert rows["greenhouse:2"]["updated"] == ""


def test_saving_the_same_action_keeps_the_date(tmp_path):
    path = tmp_path / "decisions.csv"
    Decisions.load(path).append([posting(1)], "2026-12-01")
    Decisions.load(path).set_action("greenhouse:1", "skipped", today="2026-12-05")
    Decisions.load(path).set_action("greenhouse:1", "skipped", today=TODAY)
    assert read_rows(path)[0]["updated"] == "2026-12-05"


def test_other_changes_keep_the_date(tmp_path):
    path = tmp_path / "decisions.csv"
    Decisions.load(path).append([posting(1)], "2026-12-01")
    Decisions.load(path).update({"greenhouse:1": {"ai_label": "maybe"}}, today=TODAY)
    assert read_rows(path)[0]["updated"] == ""


def test_add_column_extends_only_the_header(tmp_path):
    path = tmp_path / "decisions.csv"
    original = b"\xef\xbb\xbf" + FILE.replace("\n", "\r\n").encode("utf-8")
    path.write_bytes(original)
    decisions = Decisions.load(path)
    assert decisions.add_column("updated") is True
    header = HEADER.rstrip("\n").encode("utf-8")
    assert path.read_bytes() == original.replace(header, header + b",updated", 1)
    assert decisions.has_columns("updated")
    assert decisions.add_column("updated") is False


def test_add_column_to_a_missing_or_empty_file_changes_nothing(tmp_path):
    path = tmp_path / "decisions.csv"
    assert Decisions.load(path).add_column("updated") is False
    assert not path.exists()


def test_date_lands_in_an_added_column(tmp_path):
    path = tmp_path / "decisions.csv"
    write(path, FILE)
    decisions = Decisions.load(path)
    decisions.add_column("updated")
    decisions.set_action("greenhouse:2", "interviewing", today=TODAY)
    row = Decisions.load(path).row("greenhouse:2")
    assert (row["action"], row["updated"], row["notes"]) == ("interviewing", TODAY, "my, note")
