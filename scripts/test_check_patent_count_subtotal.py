#!/usr/bin/env python3
"""test_check_patent_count_subtotal.py: the agent page's patent subtotal follows the patents page, each listed name is short and stands once, and no
file of this public repository holds an application number.

The sentence "covered by 142 of the program's 149 USPTO applications (every problem area on the patents page except
<area>)" stayed at 76 of 88 on 2026-12-05 after six applications made it 82, because no rule read the subtotal. Four arms
give plan_subtotal a small enumeration. Two give long_names a name of nine words and one of ten. Four count the entries of a small page. The others
put a number into a small site, in each kind of file, and give the forms that do not count. Run: python3 scripts/test_check_patent_count_subtotal.py (exit 1 when one fails).
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_patent_count as cpc  # noqa: E402

AREAS = [{"name": "Coordination", "filings": ["First", "Second"]}, {"name": "Fleet governance", "filings": ["Third"]},
         {"name": "On-chain governance and control attribution", "filings": ["Fourth"]}]
NUMBER = "/".join(("99", "000,001"))  # invented, and put together here because the rule reads this file too


def sentence(n, left_out="on-chain governance and control attribution"):
    return (f"<p>It is covered by {n} of the program&rsquo;s 4 USPTO applications (every problem area on the "
            f'<a href="/patents/">patents page</a> except {left_out}).</p>')


def listed(*areas):
    """(the count, the faults) that the checker reads from a page with these entries in each area."""
    blocks = "".join(f'<div class="patent-area">\n<p><strong>Area {i}</strong> The problem.</p>\n<ul class="patent-filings">\n{entries}</ul>\n</div>\n'
                     for i, entries in enumerate(areas, 1))
    truth = cpc.derive_patent_truth(f'<div class="patent-areas">\n{blocks}</div>')
    return truth["n_apps"], cpc.entry_faults(truth)


def planted(files):
    """What the rule on application numbers says about a small site with these files."""
    with tempfile.TemporaryDirectory() as d:
        for rel, text in {"index.html": "<p>All 4 applications</p>\n", **files}.items():
            (Path(d) / rel).parent.mkdir(parents=True, exist_ok=True)
            (Path(d) / rel).write_text(text, encoding="utf-8")
        real, cpc.ROOT = cpc.ROOT, Path(d)
        try:
            return cpc.check_no_numbers()[0]
        finally:
            cpc.ROOT = real


def main():
    right, stale, renamed, gone = sentence(3), sentence(2), sentence(3, "custody"), "<p>Covered by many applications.</p>"
    arms = [
        ("the right subtotal passes and is counted", cpc.plan_subtotal(right, AREAS), lambda r: r[0] == right and not r[1] and len(r[2]) == 1),
        ("a stale subtotal is named and rewritten", cpc.plan_subtotal(stale, AREAS), lambda r: r[0] == right and len(r[1]) == 1),
        ("an unknown area is a problem, never a pass", cpc.plan_subtotal(renamed, AREAS), lambda r: r[0] == renamed and len(r[1]) == 1),
        ("a reworded sentence is a problem, never a pass", cpc.plan_subtotal(gone, AREAS), lambda r: r[0] == gone and len(r[1]) == 1),
    ]
    nine = "one two three four five six seven eight nine"
    named = [{"name": "Coordination", "filings": [nine]}, {"name": "Fleet governance", "filings": [nine + " ten"]}]
    arms += [
        ("a name of nine words passes", cpc.long_names(named[:1]), lambda r: r == []),
        ("a name of ten words is named", cpc.long_names(named), lambda r: r == [(nine + " ten", 10)]),
    ]
    first, second = "<li>First name</li>\n", "<li>Second name</li>\n"
    arms += [
        ("the count is the number of entries", listed(first + second, "<li>Third name</li>\n"), lambda r: r == (3, [])),
        ("a name that stands twice is a problem", listed(first + second, "<li>First  Name</li>\n"), lambda r: len(r[1]) == 1 and '"first name"' in r[1][0]),
        ("an entry without a name is a problem", listed(first, "<li> </li>\n"), lambda r: len(r[1]) == 1 and "without a name" in r[1][0]),
        ("an entry that does not end is a problem, never a lower count", listed("<li>First name\n" + second), lambda r: r[0] == 2 and len(r[1]) == 1),
    ]
    arms.append(("a site without a number passes", planted({}), lambda r: r == []))
    for rel in ("patents/index.html", "script.js", "patents/patents.json", "data/list.csv", "llms.txt", "sitemap.xml", "scripts/hooks/a.py", ".github/workflows/a.yml", "LICENSE"):
        arms.append((f"a number in {rel} is a problem that names the line and not the number", planted({rel: f"one\ntwo {NUMBER} three\n"}),
                     lambda r, rel=rel: len(r) == 1 and r[0].startswith(f"{rel}:2: 1 ") and NUMBER not in r[0]))
    bare = NUMBER.replace(",", "")
    arms += [
        ("without its comma it counts beside a word for an application", planted({"a.html": f"<p>Application No. {bare}</p>\n"}), lambda r: len(r) == 1),
        ("without its comma and without such a word it passes", planted({"a.html": f"<p>Run {bare}</p>\n"}), lambda r: r == []),
        ("a longer number passes", planted({"a.html": f"<p>Application 1{NUMBER} and {NUMBER}1</p>\n"}), lambda r: r == []),
        ("a picture and the folders of other tools are not read", planted({rel: NUMBER for rel in ("a.png", "node_modules/a.js", ".git/a.txt", "_site/index.html")}), lambda r: r == []),
    ]
    failed = [name for name, got, ok in arms if not ok(got)]
    for name in failed:
        print("FAIL " + name)
    print(f"{len(arms) - len(failed)} of {len(arms)} arm(s) passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
