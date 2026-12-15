"""tools/check_vendored.py, offline: the hand-typed version ranges of
GitHub advisories, the merge of both advisory sources, and the report
that tools/vendored-issue.sh reads."""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("check_vendored", ROOT / "tools/check_vendored.py")
cv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cv)


@pytest.mark.parametrize("version, ranges, hit", [
    ("6.21.4", "< 7.0.0", True),
    ("7.4.0", "< 7.4.0", False),
    ("4.1.1", ">= 2.0, <= 4.1.1", True),
    ("4.1.5", ">=2.1, <=4.1.3", False),
    ("4.1.2", "= 4.1.2", True),
    ("4.1.5", "= 4.1.2", False),
    ("2.8.4", "2.8.4", True),        # a bare version, as soupsieve writes it
    ("4.1.5", "2.8.4", False),
    ("4.1.5", "all versions", True),  # unreadable: a person must look
    ("4.1.5", None, True),
])
def test_affected_reads_hand_typed_ranges(version, ranges, hit):
    assert cv.affected(version, ranges) is hit


def test_advisories_merge_both_sources_across_pages(monkeypatch):
    def advisory(gid, ranges, name="pypdf"):
        return {"ghsa_id": gid, "cve_id": None, "summary": gid.lower(),
                "vulnerabilities": [{"package": {"name": name},
                                     "vulnerable_version_range": ranges}]}

    def fetch(url, data=None):
        if url == cv.OSV_QUERY:
            return json.dumps({"vulns": [
                {"id": "PYSEC-1", "aliases": ["GHSA-both"], "summary": "both"}]}), None
        if url == "page2":
            return json.dumps([advisory("GHSA-typo", "< 7.0", name="pypi"),
                               advisory("GHSA-sibling", ">=2.2.0", name="PyPDF2")]), None
        return json.dumps([advisory("GHSA-both", "< 7.0"), advisory("GHSA-old", "< 6.0")]), "page2"

    monkeypatch.setattr(cv, "fetch", fetch)
    pkg = {"name": "pypdf", "version": "6.21.4", "github": "py-pdf/pypdf"}
    assert cv.advisories(pkg) == [("GHSA-typo", "ghsa-typo"), ("PYSEC-1", "both")]


def test_a_check_that_cannot_run_is_a_finding(monkeypatch, tmp_path):
    def down(*_):
        raise OSError("no route")

    monkeypatch.setattr(cv, "fetch", down)
    pkg = {"name": "p", "version": "1", "github": None,
           "artifact": {"filename": "p.whl", "url": "u", "sha256": "0"}}
    findings, newest = cv.check(pkg, tmp_path)
    assert [key for key, _ in findings] == ["error:p:drift", "error:p:release", "error:p:advisory"]
    assert newest is None


def test_report_names_its_findings_and_defuses_outside_text():
    pkg = {"name": "pypdf", "version": "1"}
    text = cv.report([(pkg, [("GHSA-b:pypdf", "b @someone [x](http://e)\n# h"),
                             ("GHSA-a:pypdf", "a")], "2")])
    assert text.splitlines()[0] == "<!-- vendored-check: GHSA-a:pypdf GHSA-b:pypdf -->"
    assert "- b (at)someone x(http://e) # h" in text
    # what vendored-issue.sh takes for "nothing found"
    assert cv.report([(pkg, [], "1")]).splitlines()[0] == "<!-- vendored-check:  -->"


def test_every_record_names_its_advisory_source():
    for pkg in json.loads(cv.RECORD.read_text()):
        assert "github" in pkg, f"{pkg['name']}: set `github` to owner/repo, or null"
