# 0018. Description text format

Date: 2026-12-08
Status: Accepted

## Context
- Greenhouse sends HTML. Ashby and Lever send plain text, with Lever's lists as HTML.
- Ashby's plain text often has three or more line breaks in a row and lines of only spaces. It marks bullets with `- `, indented for nested items.
- Measured on 9,700 stored postings and three live Greenhouse boards (2026-12-08). Live Greenhouse markup uses `<p>` inside list items, `<br><br>` as a paragraph break, and empty `<p>&nbsp;</p>` as spacers.

## Decisions
- Every description is stored as plain text in one format:
  - Paragraphs, headings and lists are separated by one blank line. Never more than one blank line in a row.
  - List items are one line each, marked `- `, or `1. `, `2. ` for numbered lists. Nested items are indented two spaces per level.
  - `<br>` starts a new line; two in a row leave one blank line. `<div>` and table rows start a new line.
  - Inside a line, runs of spaces, tabs and line breaks from the HTML source become one space.
- `tidy_text` cleans every source's text: lines of only spaces become blank, blank lines collapse to one, leading and trailing blank lines are dropped. Leading spaces on a line are kept, so plain-text indentation survives.
- The HTML converter uses the standard library's `HTMLParser`. inscriptis, a layout-aware converter, was considered; the needs here are small and it would not clean plain-text sources.
- Stored postings take the new format on their next fetch.
