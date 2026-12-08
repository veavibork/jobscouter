from html.parser import HTMLParser

import pytest

from jobscouter.sources._html import _TextExtractor, html_to_text, tidy_text


def test_extractor_does_not_overwrite_parser_internals():
    own = set(vars(_TextExtractor())) - set(vars(HTMLParser()))
    assert own
    assert all(name.startswith("_text_") or name == "parts" for name in own)


def test_paragraphs_are_separated_by_one_blank_line():
    markup = "<p>First para.</p><p>Second para.</p>"
    assert html_to_text(markup) == "First para.\n\nSecond para."


def test_headings_get_their_own_paragraph():
    markup = "<h2>About us</h2><p>We build things.</p>"
    assert html_to_text(markup) == "About us\n\nWe build things."


def test_list_items_are_bulleted_lines_with_space_around_the_list():
    markup = "<p>You will:</p><ul><li>Plan</li><li>Build</li></ul><p>Apply now.</p>"
    assert html_to_text(markup) == "You will:\n\n- Plan\n- Build\n\nApply now."


def test_numbered_lists_keep_their_numbers():
    assert html_to_text("<ol><li>Apply</li><li>Interview</li></ol>") == "1. Apply\n2. Interview"


def test_nested_lists_are_indented():
    markup = "<ul><li>Build<ul><li>Test</li><li>Ship</li></ul></li><li>Learn</li></ul>"
    assert html_to_text(markup) == "- Build\n  - Test\n  - Ship\n- Learn"


def test_paragraphs_inside_list_items_stay_single_lines():
    markup = "<ul><li><p>Plan</p></li>\n<li>\n  <p>Build</p></li></ul>"
    assert html_to_text(markup) == "- Plan\n- Build"


def test_list_items_outside_a_list_are_bulleted():
    assert html_to_text("<li>Plan</li><li>Build</li>") == "- Plan\n- Build"


def test_empty_list_items_leave_no_marker():
    assert html_to_text("<ul><li> </li><li>Build</li></ul>") == "- Build"


def test_line_breaks_and_double_line_breaks():
    assert html_to_text("one<br>two<br><br>three") == "one\ntwo\n\nthree"


def test_spacer_paragraphs_collapse_to_one_blank_line():
    markup = "<p>One.</p><p>&nbsp;</p><p> </p><p><br></p><p>Two.</p>"
    assert html_to_text(markup) == "One.\n\nTwo."


def test_divs_break_lines_without_a_blank_line():
    assert html_to_text("<div>One</div><div>Two</div>") == "One\nTwo"


def test_inline_tags_and_spaces_stay_inside_the_line():
    markup = "<p>Build <b>great</b>\n   things&nbsp;daily.</p>"
    assert html_to_text(markup) == "Build great things daily."


def test_skipped_tags_add_no_text():
    assert html_to_text("<style>p {}</style><p>Text</p><script>x()</script>") == "Text"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("One.\n\n\n\nTwo.", "One.\n\nTwo."),
        ("One.\n  \t\n \nTwo.", "One.\n\nTwo."),
        ("One.\r\n\r\nTwo.\rThree.", "One.\n\nTwo.\nThree."),
        ("\n\nOne.  \n\n", "One."),
        ("One   big\tline.", "One big line."),
        ("One.\nTwo.", "One.\nTwo."),
        (" - Plan\n   - Test", " - Plan\n   - Test"),
        ("", ""),
    ],
)
def test_tidy_text(raw, expected):
    assert tidy_text(raw) == expected
