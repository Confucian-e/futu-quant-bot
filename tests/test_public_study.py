import json
import re
from pathlib import Path
from xml.etree import ElementTree

from examples.publish_study import public_data, publish

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


def test_public_study_rebuild(tmp_path):
    page = (DOCS / "research/aapl.html").read_text()
    data = json.loads(page.split("const {rows,digest}=")[1].split(";\n")[0])
    assert len(data["rows"]) == 90
    assert len({(r["name"], r["interval"], r["case"]) for r in data["rows"]}) == 90
    assert {r["rid"] for r in data["rows"]} == {f"A{i:02}" for i in range(1, 91)}
    for row in data["rows"]:
        assert len(row["curve"]) == 48
        assert round(row["curve"]["2026-12"] * 100, 2) == round(float(row["summary"]["net"]), 2)
        row.update(rid="private-run", account="private-account")
        row["summary"]["private"] = "private-value"
    data["rows"].reverse()
    publish(public_data(data), tmp_path)
    for file in tmp_path.rglob("*"):
        if file.is_file():
            assert file.read_bytes() == (DOCS / file.relative_to(tmp_path)).read_bytes()
            if file.suffix == ".svg":
                ElementTree.parse(file)


def test_document_links():
    for page in [ROOT / "README.md", *DOCS.rglob("*.md")]:
        for target in re.findall(r"\]\(([^)]+)\)", page.read_text()):
            if not target.startswith(("https://", "http://", "#")):
                assert (page.parent / target.split("#")[0]).is_file(), (page, target)
