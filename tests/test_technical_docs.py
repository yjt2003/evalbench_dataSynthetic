import re
from pathlib import Path

from retrieval.knowledge import GUIDES, notes


def test_local_guides_are_reachable_and_indexed():
    docs = Path("docs")
    overview = (docs / "technical-overview.md").read_text(encoding="utf8")
    modules = list((docs / "modules").glob("*.md"))
    assert modules and all(f"modules/{path.name}" in overview for path in modules)
    sources = {section["source"] for section in notes()}
    for path in [docs / name for name in GUIDES] + modules:
        assert path.as_posix() in sources
        for link in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf8")):
            if not link.startswith(("https://", "http://", "#")):
                assert (path.parent / link.split("#")[0]).exists(), (path, link)
