import pytest
import yaml

from jobscouter.watchlist_edit import WatchlistEditError, add_boards


def edit(tmp_path, text, additions, raw=False):
    path = tmp_path / "watchlist.yml"
    data = text.encode("utf-8") if not raw else text
    path.write_bytes(data)
    added = add_boards(path, additions)
    return path.read_bytes().decode("utf-8"), added


def test_adds_to_flow_lists(tmp_path):
    text, added = edit(
        tmp_path, "greenhouse: [a, b]\nlever: []\n", {"greenhouse": ["c"], "lever": ["d"]}
    )
    assert text == "greenhouse: [a, b, c]\nlever: [d]\n"
    assert added == {"greenhouse": ["c"], "lever": ["d"]}


def test_keeps_comments(tmp_path):
    text, _ = edit(tmp_path, "# my boards\ngreenhouse: [a]  # mine\n", {"greenhouse": ["c"]})
    assert text == "# my boards\ngreenhouse: [a, c]  # mine\n"


def test_adds_to_a_flow_list_over_several_lines(tmp_path):
    text, _ = edit(tmp_path, "greenhouse: [a,\n  b]\ncargo: true\n", {"greenhouse": ["c"]})
    assert text == "greenhouse: [a,\n  b, c]\ncargo: true\n"


def test_adds_to_block_lists(tmp_path):
    text, _ = edit(tmp_path, "ashby:\n  - a\n  - b\ncargo: true\n", {"ashby": ["c"]})
    assert text == "ashby:\n  - a\n  - b\n  - c\ncargo: true\n"


def test_adds_a_missing_source(tmp_path):
    text, _ = edit(tmp_path, "greenhouse: [a]", {"lever": ["x"]})
    assert text == "greenhouse: [a]\nlever: [x]\n"


def test_boards_already_watched_are_not_added_again(tmp_path):
    path = tmp_path / "watchlist.yml"
    path.write_bytes(b"ashby: [Acme]\n")
    assert add_boards(path, {"ashby": ["acme"]}) == {}
    assert path.read_bytes() == b"ashby: [Acme]\n"


def test_repeated_additions_are_added_once(tmp_path):
    text, added = edit(tmp_path, "lever: []\n", {"lever": ["x", "X"]})
    assert text == "lever: [x]\n"
    assert added == {"lever": ["x"]}


def test_keeps_windows_line_endings_and_bom(tmp_path):
    raw = "﻿greenhouse: [a]\r\ncargo: true\r\n".encode()
    text, _ = edit(tmp_path, raw, {"lever": ["x"]}, raw=True)
    assert text == "﻿greenhouse: [a]\r\ncargo: true\r\nlever: [x]\r\n"


@pytest.mark.parametrize("slug", ["123", "true", "null", "1e3"])
def test_names_yaml_would_misread_are_quoted(tmp_path, slug):
    text, _ = edit(tmp_path, "lever: [a]\n", {"lever": [slug]})
    assert yaml.safe_load(text)["lever"] == ["a", slug]


@pytest.mark.parametrize("text", ["greenhouse: &mine [a]\n", "greenhouse: !!seq [a]\n"])
def test_unexpected_layouts_change_nothing(tmp_path, text):
    path = tmp_path / "watchlist.yml"
    path.write_bytes(text.encode())
    with pytest.raises(WatchlistEditError, match="greenhouse: c"):
        add_boards(path, {"greenhouse": ["c"]})
    assert path.read_bytes() == text.encode()


@pytest.mark.parametrize(
    "text", ["greenhouse: [a\n", "greenhouse: a\n", "greenhouse: {a: 1}\n", "lever:\n"]
)
def test_an_invalid_watchlist_is_left_alone(tmp_path, text):
    path = tmp_path / "watchlist.yml"
    path.write_bytes(text.encode())
    with pytest.raises(WatchlistEditError, match="can't read it"):
        add_boards(path, {"greenhouse": ["c"]})
    assert path.read_bytes() == text.encode()


def test_nothing_to_add_leaves_the_file_alone(tmp_path):
    path = tmp_path / "watchlist.yml"
    path.write_bytes(b"lever: [a]\n")
    assert add_boards(path, {}) == {}
    assert path.read_bytes() == b"lever: [a]\n"
