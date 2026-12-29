#!/usr/bin/env python3
"""test_check_patent_count_subtotal.py: the agent page's patent subtotal follows the patents page, and each listed name is short.

The sentence "covered by 142 of the program's 149 USPTO applications (every problem area on the patents page except
<area>)" stayed at 76 of 88 on 2026-12-05 after six applications made it 82, because no rule read the subtotal. Four arms
give plan_subtotal a small enumeration. The last two give long_names a name of nine words and one of ten. Run: python3 scripts/test_check_patent_count_subtotal.py (exit 1 when one fails).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_patent_count as cpc  # noqa: E402

AREAS = [{"name": "Coordination", "apps": ["64/000,001", "64/000,002"]}, {"name": "Fleet governance", "apps": ["64/000,003"]},
         {"name": "On-chain governance and control attribution", "apps": ["64/000,004"]}]


def sentence(n, left_out="on-chain governance and control attribution"):
    return (f"<p>It is covered by {n} of the program&rsquo;s 4 USPTO applications (every problem area on the "
            f'<a href="/patents/">patents page</a> except {left_out}).</p>')


def main():
    right, stale, renamed, gone = sentence(3), sentence(2), sentence(3, "custody"), "<p>Covered by many applications.</p>"
    arms = [
        ("the right subtotal passes and is counted", cpc.plan_subtotal(right, AREAS), lambda r: r[0] == right and not r[1] and len(r[2]) == 1),
        ("a stale subtotal is named and rewritten", cpc.plan_subtotal(stale, AREAS), lambda r: r[0] == right and len(r[1]) == 1),
        ("an unknown area is a problem, never a pass", cpc.plan_subtotal(renamed, AREAS), lambda r: r[0] == renamed and len(r[1]) == 1),
        ("a reworded sentence is a problem, never a pass", cpc.plan_subtotal(gone, AREAS), lambda r: r[0] == gone and len(r[1]) == 1),
    ]
    nine = "one two three four five six seven eight nine"
    named = [{"name": "Coordination", "filings": [{"title": nine, "application_number": "64/000,001"}]},
             {"name": "Fleet governance", "filings": [{"title": nine + " ten", "application_number": "64/000,003"}]}]
    arms += [
        ("a name of nine words passes", cpc.long_names(named[:1]), lambda r: r == []),
        ("a name of ten words is named with its number", cpc.long_names(named), lambda r: r == [("64/000,003", 10)]),
    ]
    failed = [name for name, got, ok in arms if not ok(got)]
    for name in failed:
        print("FAIL " + name)
    print(f"{len(arms) - len(failed)} of {len(arms)} arm(s) passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
