#!/usr/bin/env python3
"""test_check_patent_count_split_runs.py: --write never claims agreement while a resume still states a stale count.

Word splits a sentence into text runs at will. On 2026-12-24 a stale number whose noun stood in the next run was passed
over by --write, which then said that every mention agreed and exited 0, while the check mode still failed. Each arm
writes one small resume. Run: python3 scripts/test_check_patent_count_split_runs.py (exit 1 when one fails).
"""
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_patent_count as cpc  # noqa: E402

ONE = "<w:r><w:t>{} USPTO applications</w:t></w:r>"
TWO = '<w:r><w:t>{}</w:t></w:r><w:r><w:t xml:space="preserve"> USPTO applications</w:t></w:r>'


def write_mode(form, stated, n_apps):
    """(problems, the number the document states afterwards) for one resume, with no PDF converter run."""
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "resumes").mkdir()
        doc = Path(d) / "resumes" / "Zukowski_Resume_Test.docx"
        with zipfile.ZipFile(doc, "w") as z:
            z.writestr("word/document.xml", "<w:p>" + form.format(stated) + "</w:p>")
        cpc.ROOT, real = Path(d), cpc.subprocess.run
        cpc.subprocess.run = lambda *a, **k: None
        try:
            problems, _, _ = cpc.check_and_sync_resumes(n_apps, None, True)
        finally:
            cpc.subprocess.run = real
        with zipfile.ZipFile(doc) as z:
            text = z.read("word/document.xml").decode("utf-8")
    return problems, text.split("<w:t>")[1].split(" ")[0].split("<")[0]


def main():
    arms = [
        ("a stale count in one run is rewritten", write_mode(ONE, 12, 15), lambda r: not r[0] and r[1] == "15"),
        ("a stale count split from its noun is reported", write_mode(TWO, 12, 15), lambda r: len(r[0]) == 1 and r[1] in ("12", "15")),
        ("the right count split from its noun passes", write_mode(TWO, 15, 15), lambda r: not r[0] and r[1] == "15"),
    ]
    failed = [name for name, got, ok in arms if not ok(got)]
    for name in failed:
        print("FAIL " + name)
    print(f"{len(arms) - len(failed)} of {len(arms)} arm(s) passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
