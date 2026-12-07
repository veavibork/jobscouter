from pathlib import Path

ADR_DIR = Path(__file__).resolve().parent.parent / "docs" / "adr"


def test_every_adr_is_in_the_index():
    index = (ADR_DIR / "README.md").read_text(encoding="utf-8")
    for adr in ADR_DIR.glob("[0-9][0-9][0-9][0-9]-*.md"):
        assert f"]({adr.name})" in index, f"{adr.name} is missing from docs/adr/README.md"
