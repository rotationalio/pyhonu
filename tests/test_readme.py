"""
Test README.md, which is also the description of the package on PyPI.
"""

import re
import ast

from pathlib import Path

import pytest

README = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")

PYTHON = re.findall(r"^```python\n(.*?)^```$", README, re.MULTILINE | re.DOTALL)
LINKS = re.findall(r"\]\(([^)]+)\)", README)

# The anchors that headings get: lowercase, without punctuation, joined by dashes.
ANCHORS = {
    "#" + re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
    for heading in re.findall(r"^#+ (.+)$", README, re.MULTILINE)
}


def test_has_snippets_and_links():
    assert PYTHON and LINKS


@pytest.mark.parametrize(
    "snippet", [pytest.param(code, id=str(i)) for i, code in enumerate(PYTHON)]
)
def test_snippet_compiles(snippet: str):
    compile(snippet, "README.md", "exec", ast.PyCF_ONLY_AST)


@pytest.mark.parametrize("link", [pytest.param(link, id=link) for link in LINKS])
def test_link_works_on_pypi(link: str):
    # PyPI shows the README alone, so a link to a file of the repository is broken
    assert link.startswith("https://") or link in ANCHORS
