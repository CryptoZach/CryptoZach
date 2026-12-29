#!/usr/bin/env python3
"""test_render_fleet_tables.py: the gate rows and the counts of checks and findings follow one measurement.

Every arm works on copies of the agent page and script.js, with a synthetic measurement, so it needs no fleet.
Run: python3 scripts/test_render_fleet_tables.py    (exit 0 when every arm passes, 1 when one fails)
"""
import copy
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import render_fleet_tables as rft  # noqa: E402

TOTALS = ("Totals: 12 HARD-FAIL (9 suppressable + 3 unsuppressable) + 28 warn-only = 40 checks (33 top-level Checks 0-32 + "
          "7 sub-checks 4b-admission)")
QUEUE = '# a banner\n{"counts":{"ESCALATED":4,"CLOSED":3000,"AUTHOR":5,"LISTED":1100,"CLAIMED":6},"anchor":{}}\n'


def gate():
    def cls(name, refused, overridden, first, amb=(0, 0)):
        return {"class": name, "refused": refused, "overridden": overridden, "first_seen": first,
                "ambiguous": {"refused": amb[0], "overridden": amb[1]}}
    classes = [cls("pipe_exit_misread", 2999, 1, "2026-08-08"), cls("a_kind", 500, 0, "2026-08-30"),
               cls("stash_destroy", 90, 10, "2026-07-11", (0, 2)), cls("a_later_kind", 7, 1, "2026-12-01"),
               cls("another_later_kind", 4, 0, "2026-12-09")]
    return {"classes": classes, "stopped": 3600, "overridden": 12, "attempts": 3612, "cutoff_date": "2031-04-15", "machines": 3,
            "harness": {"refused": 5, "overridden": 2}, "flagged": {"refused": 0, "overridden": 2},
            "log_starts": ["2026-07-10", "2026-08-30"]}


def raises(fn, text):
    try:
        fn()
    except ValueError as e:
        return text in str(e)
    return False


def main():
    failed = []

    def arm(name, ok, detail=""):
        print("%s  %s%s" % ("PASS" if ok else "FAIL", name, "" if ok else "  (%s)" % (detail,)))
        if not ok:
            failed.append(name)

    tmp = Path(tempfile.mkdtemp(prefix="fleet_tables_"))
    try:
        for rel in (rft.PAGE_REL, rft.JS_REL):
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(HERE.parent / rel, tmp / rel)
        read = lambda rel: (tmp / rel).read_text(encoding="utf-8")
        arm("the page as it stands agrees with itself", rft.check(tmp) == [], rft.check(tmp))

        g = gate()
        rft.write_gates(tmp, g, "all three of the fleet's machines", "all three machines")
        page, js = read(rft.PAGE_REL), read(rft.JS_REL)
        arm("the rows sum to the measurement, with the kinds that have no words here counted together",
            '3 other kinds, counted together</th><td class="ai-num">511</td><td class="ai-num">1</td>' in page
            and "The rows sum to 3,600 blocked and 12 exceptions" in page and page.count('<th scope="row">Treating a failed command') == 1)
        arm("a kind without words is never named", not any(c["class"] in page + js for c in g["classes"]))
        arm("the explorer carries the same rows and day", ">5 on all three machines<" in js
            and "through 2031-04-15" in js and "2,999 blocked, 1 exception'" in js and "90 blocked, 10 exceptions'" in js)
        arm("a hold rate is floored, never rounded up", "hold: 99.9, badge: '99.9% held · 2,999 blocked" in js)
        got = rft.check(tmp)
        arm("a table that moved without the headline is refused", any("the headline says" in p for p in got), got)
        arm("a second write changes nothing", rft.write_gates(tmp, g, "all three of the fleet's machines", "all three machines") == [])
        bad = copy.deepcopy(g)
        bad["stopped"] += 1
        before = read(rft.PAGE_REL)
        arm("classes that do not sum to the headline are refused, with nothing written",
            raises(lambda: rft.write_gates(tmp, bad, "m", "m"), "do not sum") and read(rft.PAGE_REL) == before)
        bad = copy.deepcopy(g)
        bad["classes"][2]["ambiguous"] = {"refused": 40, "overridden": 0}
        arm("a caption claim that the figures deny is refused", raises(lambda: rft.write_gates(tmp, bad, "m", "m"), "which the caption denies"))
        bad = copy.deepcopy(g)
        bad["classes"][1]["ambiguous"] = {"refused": 490, "overridden": 0}
        arm("the same claim is held for the sum of the kinds counted together, where no single share rises",
            raises(lambda: rft.write_gates(tmp, bad, "m", "m"), "the kinds counted together rises"))
        bad = copy.deepcopy(g)
        bad["classes"] = [c for c in bad["classes"] if c["class"] in rft.LABELS]
        bad["stopped"], bad["overridden"] = 3089, 11
        arm("a measurement with nothing to count together is refused", raises(lambda: rft.write_gates(tmp, bad, "m", "m"), "reword the table"))

        for rel in (rft.PAGE_REL, rft.JS_REL):
            shutil.copy(HERE.parent / rel, tmp / rel)
        c, q = rft.parse_checks(TOTALS), rft.parse_queue(QUEUE)
        arm("the producers' output is read", (c["checks"], q["filed"], q["closed"], q["open"]) == (40, 4115, 3000, 1115), (c, q))
        rft.write_counts(tmp, c, q, "2031-04-15")
        page = read(rft.PAGE_REL)
        arm("every place takes the counts", rft.check(tmp) == [] and page.count("4,115") == 2 and "date: pre-commit checks and findings 2031-04-15, " in page,
            rft.check(tmp))
        joined = rft.redate(page, "2026-12-21")
        arm("the date sentence joins a group of the same day, and moves out of it again",
            [d for names, d in rft.date_groups(joined) if "findings" in names and len(names) > 2] == ["2026-12-21"]
            and rft.redate(joined, "2031-04-15") == page, rft.date_groups(joined))
        arm("script.js takes the check count", ", 40 pre-commit checks" in read(rft.JS_REL))
        (tmp / rft.PAGE_REL).write_text(page.replace('<td class="ai-val">40 checks</td>', '<td class="ai-val">39 checks</td>'), encoding="utf-8")
        got = rft.check(tmp)
        arm("one stale count is refused", len(got) == 1 and "39" in got[0], got)
        (tmp / rft.PAGE_REL).write_text(page.replace("Findings closed</p>", "Findings settled</p>"), encoding="utf-8")
        arm("a reworded sentence is refused, never passed over", any("expected 1" in p for p in rft.check(tmp)))
        arm("a queue state this page does not name is refused", raises(lambda: rft.parse_queue(QUEUE.replace("LISTED", "PARKED")), "PARKED"))
        arm("an empty summary is refused", raises(lambda: rft.parse_queue("nothing\n"), "no counts"))
        arm("a Totals line that does not add up is refused", raises(lambda: rft.parse_checks(TOTALS.replace("33 top", "32 top")), "is not 40"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("%d failed" % len(failed) if failed else "all arms passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
