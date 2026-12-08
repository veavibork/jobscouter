"""Turn job board HTML into plain text."""

import re
from html.parser import HTMLParser

_PARAGRAPH_TAGS = {
    "p", "table", "section", "blockquote", "hr",
    "h1", "h2", "h3", "h4", "h5", "h6",
}  # fmt: skip
_LIST_TAGS = {"ul", "ol"}
_LINE_TAGS = {"li", "tr", "div"}
_SKIP_TAGS = {"script", "style", "template"}
_LINE, _PARAGRAPH = 1, 2
_INDENT = "  "
_BULLET = "- "


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._text_skip_depth = 0
        self._text_break = 0
        self._text_marker = ""
        self._text_lists: list[list] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in _SKIP_TAGS:
            self._text_skip_depth += 1
        elif tag == "br":
            self._text_break = min(_PARAGRAPH, self._text_break + 1)
        elif tag in _LIST_TAGS:
            self._block()
            self._text_lists.append([tag == "ol", 0])
        elif tag == "li":
            self._break(_LINE)
            self._text_marker = self._item_marker()
        else:
            self._block_or_line(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._text_skip_depth = max(0, self._text_skip_depth - 1)
        elif tag in _LIST_TAGS:
            if self._text_lists:
                self._text_lists.pop()
            self._block()
        elif tag != "br":
            if tag == "li":
                self._text_marker = ""
            self._block_or_line(tag)

    def handle_data(self, data: str) -> None:
        if self._text_skip_depth:
            return
        text = re.sub(r"\s+", " ", data)
        at_line_start = not self.parts or self._text_break or self._text_marker
        if at_line_start:
            text = text.lstrip()
        if not text:
            return
        if self._text_break and self.parts:
            self.parts.append("\n" * self._text_break)
        self._text_break = 0
        self.parts.append(self._text_marker + text)
        self._text_marker = ""

    def _item_marker(self) -> str:
        if not self._text_lists:
            return _BULLET
        self._text_lists[-1][1] += 1
        ordered, count = self._text_lists[-1]
        indent = _INDENT * (len(self._text_lists) - 1)
        return indent + (f"{count}. " if ordered else _BULLET)

    def _block_or_line(self, tag: str) -> None:
        if tag in _PARAGRAPH_TAGS:
            self._block()
        elif tag in _LINE_TAGS:
            self._break(_LINE)

    def _block(self) -> None:
        self._break(_LINE if self._text_lists else _PARAGRAPH)

    def _break(self, size: int) -> None:
        self._text_break = max(self._text_break, size)


def tidy_text(text: str) -> str:
    lines: list[str] = []
    for raw in text.splitlines():
        body = " ".join(raw.split())
        line = " " * (len(raw) - len(raw.lstrip())) + body if body else ""
        if line or (lines and lines[-1]):
            lines.append(line)
    return "\n".join(lines).strip("\n")


def html_to_text(markup: str) -> str:
    parser = _TextExtractor()
    parser.feed(markup)
    parser.close()
    return tidy_text("".join(parser.parts))
