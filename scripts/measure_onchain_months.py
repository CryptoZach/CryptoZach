#!/usr/bin/env python3
"""measure_onchain_months.py: the homepage's "Months of on-chain data" tile, counted from the series it describes.

Why this exists
---------------
scripts/program_stats.json held the figure (onchain_months) as a hand-kept value with a prose note, and every move, 34 to
35, 43, 45 and 46, was a hand edit. Queue entry (workflow repository, handoff/unowned/):
site-homepage-onchain-months-tile-has-no-producer-only-a-hand-kept-registry-value.

The count
---------
The months from February 2023 through the last calendar month the program's data covers whole, both included. Two
datasets make up the span: Routing the Dollar's panel (February 2023 through January 2026) and the weekly stablecoin
issuance series (handoff/measurements/onchain_trackers/stablecoin_issuance/weekly.csv in the workflow repository, one row
set a week, each week named by its Monday). A month counts once the series holds a week that ends on or after its last
day. The series must start before the panel ends and hold every week since, or this refuses: a gap is not data.

Usage
-----
    python3 scripts/measure_onchain_months.py [--check]    # exit 1 when the registry says another value
    python3 scripts/measure_onchain_months.py --write      # set the registry and the homepage's line, then run
                                                           # scripts/render_home_stats.py --write for the tile
    python3 scripts/measure_onchain_months.py --selftest
CZ_WORKFLOW_REPO names the workflow repository, read at its origin/main. Exit 2: the series could not be read, or it has a
gap, and nothing was written.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERIES = "handoff/measurements/onchain_trackers/stablecoin_issuance/weekly.csv"
FIRST = (2023, 2)
PANEL_END = dt.date(2026, 1, 31)
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
          "December"]
SPAN = re.compile(r"(Figures current as of )[A-Z][a-z]+ \d{4}(\. .*?months of on-chain data spans February 2023 to )[A-Z][a-z]+ \d{4}")


def last_whole_month(weeks: list) -> tuple:
    """(year, month) of the last month the weeks cover whole. `weeks` are the Mondays the series holds."""
    days = sorted({dt.date.fromisoformat(w) for w in weeks})
    if not days:
        raise ValueError("the weekly series holds no week")
    if days[0] > PANEL_END:
        raise ValueError(f"the weekly series starts {days[0]}, after the panel ends")
    for a, b in zip(days, days[1:]):
        if (b - a).days != 7:
            raise ValueError(f"the weekly series has no data between the weeks of {a} and {b}")
    day_after = days[-1] + dt.timedelta(days=7)
    before = day_after.replace(day=1) - dt.timedelta(days=1)
    return before.year, before.month


def count(year: int, month: int) -> int:
    return (year - FIRST[0]) * 12 + month - FIRST[1] + 1


def read_weeks(wf: Path) -> list:
    p = subprocess.run(["git", "-C", str(wf), "show", "origin/main:" + SERIES], capture_output=True, text=True, timeout=120)
    if p.returncode:
        raise ValueError("the weekly series could not be read at origin/main of the workflow repository")
    return [row["week"] for row in csv.DictReader(io.StringIO(p.stdout))]


def source_note(year: int, month: int, last_week: str) -> str:
    end = f"{MONTHS[month - 1]} {year}"
    return (f"Written by scripts/measure_onchain_months.py: the whole months from February 2023 through {end}, both included. "
            "Routing the Dollar's panel covers February 2023 through January 2026, and the program's weekly stablecoin issuance "
            f"series covers every week since, through the week of {last_week}. The analyzed transfer volume ($60.6T) and that "
            "paper's sample still end January 2026.")


def selftest() -> int:
    def weeks(first, last):
        day, out = dt.date.fromisoformat(first), []
        while day <= dt.date.fromisoformat(last):
            out.append(day.isoformat())
            day += dt.timedelta(days=7)
        return out

    def refuses(ws):
        try:
            last_whole_month(ws)
        except ValueError:
            return True
        return False

    run = weeks("2024-12-30", "2026-12-21")
    arms = [
        ("the prior published counts reproduce", (count(2026, 1) - 1, count(2026, 10), count(2026, 11)) == (35, 45, 46)),
        ("a week that ends inside December leaves November the last whole month", last_whole_month(run) == (2026, 11)),
        ("the week that holds December 31 completes December", last_whole_month(run + ["2026-12-28"]) == (2026, 12)),
        ("a week that ends on a month's last day completes it", last_whole_month(weeks("2024-12-30", "2026-05-25")) == (2026, 5)),
        ("a missing week is refused", refuses(run[:40] + run[41:])),
        ("a series that starts after the panel ends is refused", refuses(weeks("2026-02-02", "2026-12-21"))),
        ("an empty series is refused", refuses([])),
    ]
    failed = [name for name, ok in arms if not ok]
    for name in failed:
        print("FAIL " + name)
    print(f"measure_onchain_months: {len(arms) - len(failed)} of {len(arms)} arm(s) passed")
    return 1 if failed else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="the default")
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    try:
        weeks = read_weeks(Path(os.environ.get("CZ_WORKFLOW_REPO", "/Users/zach/Tokenization_Systems_Website")))
        year, month = last_whole_month(weeks)
        reg_path = ROOT / "scripts" / "program_stats.json"
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
        row = next(s for s in reg["home_stats"] if s["key"] == "onchain_months")
        home_path = ROOT / "index.html"
        home = home_path.read_text(encoding="utf-8")
        if len(SPAN.findall(home)) != 1:
            raise ValueError("the homepage's line under the tiles was reworded; update SPAN with it")
    except (OSError, ValueError, KeyError, StopIteration, subprocess.TimeoutExpired) as e:
        print(f"measure_onchain_months: UNMEASURED: {e or 'the registry has no onchain_months entry'}", file=sys.stderr)
        return 2
    value, end = str(count(year, month)), f"{MONTHS[month - 1]} {year}"
    new_home = SPAN.sub(lambda m: m[1] + end + m[2] + end, home)
    if a.write:
        row["value"], row["source"] = value, source_note(year, month, max(weeks))
        text = json.dumps(reg, indent=2, ensure_ascii=False) + "\n"
        if text != reg_path.read_text(encoding="utf-8"):
            reg_path.write_text(text, encoding="utf-8")
        if new_home != home:
            home_path.write_text(new_home, encoding="utf-8")
    elif row["value"] != value or new_home != home:
        print(f"measure_onchain_months: the series gives {value} months, through {end}; the registry says {row['value']}. "
              "Run --write, then scripts/render_home_stats.py --write.")
        return 1
    print(f"measure_onchain_months: {value} months, February 2023 through {end} (weekly series through the week of {max(weeks)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
