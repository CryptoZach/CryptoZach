#!/usr/bin/env python3
"""render_fleet_tables.py: the agent page's hard-gate table, its explorer in script.js, and the counts of pre-commit
checks and findings, each written from its producer.

Why this exists
---------------
Two groups of figures on /agent-infrastructure/ had no writer. The per-class hard-gate rows (the table there and the
gates explorer in script.js) were built once by hand on 2026-11-22 and stayed at that day's 16 classes while the headline
moved to 19. The counts of pre-commit checks and ownerless findings stayed at 192 checks from 2026-09-21 while the check
list held 265. Queue entries (workflow repository, handoff/unowned/):
site-per-class-hard-gate-tables-have-no-standing-producer-and-stay-dated-2026-11-21 and
site-agent-page-carried-figures-have-no-producer-192-checks-shown-265-measured.

What it writes
--------------
1. The class table (ai-table--refusals) and the explorer's tiles and rows, between markers. The input is the same
   measurement as the headline: update_site_metrics.py calls write_gates() with it, so the two cannot part. Since
   2026-12-29 the page is a short one: LABELS names the kinds that get a row, and every other kind is counted in the last
   row, never dropped, so the rows sum to the headline and a new kind needs no words here.
2. The check and finding counts on every place of the agent page that states them, and the check count in script.js, each
   with the day it was measured (`pre_commit_staging_check.py --list-checks` and `cz_unowned_queue.sh list --summary` in
   the workflow repository).

Sentences with their own date ("By December 22, 2026, ...") stay true when the table moves, and are left to the editor.

Usage
-----
    python3 scripts/render_fleet_tables.py [--check]     # offline: the page agrees with itself (exit 1 when it does not)
    python3 scripts/render_fleet_tables.py --write-counts    # measure the checks and the queue, write them, then check
The gate rows are written by update_site_metrics.py --write. CZ_WORKFLOW_REPO names the workflow repository.
Exit 2: an input could not be read, and nothing was written.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
PAGE_REL = "agent-infrastructure/index.html"
JS_REL = "script.js"

# class: the words of its row, as HTML. A kind without words here is counted in the last row.
LABELS = {
    "pipe_exit_misread": "Treating a failed command as a success",
    "stash_destroy": "Deleting work that was set aside",
    "branch_delete": "Force-deleting a branch, a separate line of work",
}


def and_list(items: list) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def rate(refused: int, overridden: int) -> str:
    """The override rate as the page prints it: 0%, &lt;1%, or whole percent."""
    if not overridden:
        return "0%"
    pct = 100.0 * overridden / (refused + overridden)
    return "&lt;1%" if pct < 1 else "%d%%" % round(pct)


def hold(refused: int, overridden: int) -> str:
    """The hold rate to one decimal, floored, so it never reads higher than the measured one."""
    tenths = 1000 * refused // (refused + overridden)
    return "%d.%d" % (tenths // 10, tenths % 10)


def split_classes(classes: list) -> tuple:
    """(the kinds with their own row, most blocked first; the kinds counted together)."""
    own = sorted((c for c in classes if c["class"] in LABELS), key=lambda c: (-c["refused"], c["class"]))
    return own, [c for c in classes if c["class"] not in LABELS]


def grouped(rest: list) -> dict:
    n = len(rest)
    return {"refused": sum(c["refused"] for c in rest), "overridden": sum(c["overridden"] for c in rest),
            "title": "%d other kind%s, counted together" % (n, "" if n == 1 else "s")}


def gate_problem(gate: dict) -> str:
    """Why this measurement cannot be written, or ""."""
    try:
        classes = gate["classes"]
        if (sum(c["refused"] for c in classes), sum(c["overridden"] for c in classes)) != (gate["stopped"], gate["overridden"]):
            return "the classes do not sum to the headline figure"
        own, rest = split_classes(classes)
        if not own or not rest:
            return "no kind with its own row, or none to count together: reword the table"
        if not gate.get("machines") or not gate.get("log_starts"):
            return "the measurement names no machine, or no day its log starts"
        # The caption says that with every ambiguous row taken out no share of the table rises. That is arithmetic, so it is
        # checked, for each row that is printed: a sum can rise while none of its kinds does.
        for row in [[c] for c in own] + [rest]:
            r, o = sum(c["refused"] for c in row), sum(c["overridden"] for c in row)
            less = [c.get("ambiguous") or {} for c in row]
            r2, o2 = r - sum(a.get("refused", 0) for a in less), o - sum(a.get("overridden", 0) for a in less)
            if r2 + o2 and o2 * (r + o) > o * (r2 + o2):
                return "without the ambiguous rows the share of %s rises, which the caption denies" % (
                    row[0]["class"] if len(row) == 1 else "the kinds counted together")
    except (KeyError, TypeError) as e:
        return "the measurement lacks %s" % e
    return ""


def table_rows(gate: dict) -> list:
    """(words, blocked, exceptions) of every row, the kinds counted together last."""
    own, rest = split_classes(gate["classes"])
    g = grouped(rest)
    return [(LABELS[c["class"]], c["refused"], c["overridden"]) for c in own] + [(g["title"], g["refused"], g["overridden"])]


def table_lines(gate: dict, machines: str) -> list:
    row = ('  <tr><th scope="row">%s</th><td class="ai-num">%s</td><td class="ai-num">%s</td>'
           '<td class="ai-num ai-num--key">%s</td></tr>')
    rows = [row % (name, f"{r:,}", f"{o:,}", rate(r, o)) for name, r, o in table_rows(gate)]
    h, a = gate["harness"], gate["flagged"]
    caption = (
        f"Hard-gate results on {machines} through {gate['cutoff_date']}, for all {len(gate['classes'])} kinds of action. The "
        f"machines' logs start {and_list(gate['log_starts'])}. Results of automated tests are left out ({h['refused']:,} blocks and "
        f"{h['overridden']:,} exceptions). Another {a['refused']:,} blocks and {a['overridden']:,} exceptions look like a "
        "test that a person typed. They stay in, and without them no share below rises. The rows sum to "
        f"{gate['stopped']:,} blocked and {gate['overridden']:,} exceptions, the figure above.")
    return (['<table class="ai-table ai-table--effectiveness ai-table--refusals">', f"  <caption>{caption}</caption>", "  <thead>",
             '    <tr><th scope="col">Kind of action</th><th scope="col" class="ai-num-head">Times blocked</th><th scope="col" '
             'class="ai-num-head">Exceptions</th><th scope="col" class="ai-num-head">Share of exceptions</th></tr>',
             "  </thead>", "  <tbody>"] + ["  " + r for r in rows] + ["  </tbody>", "</table>"])


def explorer_lines(gate: dict, machines_short: str) -> list:
    s, o, n = gate["stopped"], gate["overridden"], gate["attempts"]
    hundredths = 10000 * s // n
    tile = '<div class="b4-stat"><span class="b4-stat__label">%s</span><span class="b4-stat__val">%s</span><span class="b4-stat__sub">%s</span></div>'
    tiles = [
        tile % ("Hold rate of all hard gates", "%d.%02d%%" % (hundredths // 100, hundredths % 100),
                f"{s:,} stopped of {n:,} attempts through {gate['cutoff_date']}; {o:,} exceptions"),
        tile % ("Kinds of hard gate", f"{len(gate['classes'])} on {machines_short}", f"Every kind counted, through {gate['cutoff_date']}")]
    q = lambda t: "'" + t.replace("\\", "\\\\").replace("'", "\\'") + "'"
    out = ["sumEl.innerHTML ="] + ["  " + q(t) + (";" if i == len(tiles) - 1 else " +") for i, t in enumerate(tiles)]
    out += ["", "var gRows = ["]
    rows = table_rows(gate)
    for i, (name, r, ov) in enumerate(rows):
        badge = f"{hold(r, ov)}% held · {r:,} blocked, {ov:,} exception{'' if ov == 1 else 's'}"
        out.append(f"  {{ name: {q(name)}, hold: {hold(r, ov)}, badge: {q(badge)} }}" + ("," if i < len(rows) - 1 else ""))
    return out + ["];"]


def region(text: str, opening: str, closing: str, lines: list) -> str:
    """`text` with everything between the two marker lines replaced, at the opening marker's indent."""
    pat = re.compile(r"^([ \t]*)" + re.escape(opening) + r"\n.*?^[ \t]*" + re.escape(closing) + r"$", re.S | re.M)
    if len(pat.findall(text)) != 1:
        raise ValueError("the marker pair %r is not there exactly once" % opening)
    return pat.sub(lambda m: "\n".join([m[1] + opening] + [(m[1] + ln) if ln else "" for ln in lines] + [m[1] + closing]), text)


HTML_MARKS = ("<!-- fleet-tables:gates START (generated by scripts/render_fleet_tables.py; do not edit by hand) -->",
              "<!-- fleet-tables:gates END -->")
JS_MARKS = ("/* fleet-tables:gates START (generated by scripts/render_fleet_tables.py; do not edit by hand) */",
            "/* fleet-tables:gates END */")


def write_gates(root: Path, gate: dict, machines: str, machines_short: str) -> list:
    """Write both breakdowns from one measurement. Returns the files changed. Raises ValueError, with nothing written, when
    the measurement cannot carry the page's sentences or a marker pair is missing."""
    why = gate_problem(gate)
    if why:
        raise ValueError(why)
    new = {}
    for rel, marks, lines in ((PAGE_REL, HTML_MARKS, table_lines(gate, machines)), (JS_REL, JS_MARKS, explorer_lines(gate, machines_short))):
        old = (root / rel).read_text(encoding="utf-8")
        text = region(old, marks[0], marks[1], lines)
        if text != old:
            new[rel] = text
    for rel, text in new.items():
        (root / rel).write_text(text, encoding="utf-8")
    return sorted(new)


# ---- the counts of checks and of findings --------------------------------------------------------------------------
TOTALS = re.compile(r"Totals: \d+ HARD-FAIL \(\d+ suppressable \+ \d+ unsuppressable\) \+ \d+ warn-only = (\d+) checks "
                    r"\((\d+) top-level Checks [^+]*\+ (\d+) sub-checks")


def parse_checks(text: str) -> dict:
    m = TOTALS.search(text)
    if not m:
        raise ValueError("--list-checks printed no Totals line this tool can read")
    total, top, sub = map(int, m.groups())
    if top + sub != total:
        raise ValueError(f"{top} top-level checks plus {sub} sub-checks is not {total}")
    return {"checks": total}


def parse_queue(text: str) -> dict:
    for line in text.splitlines():
        if line.startswith("{"):
            counts = json.loads(line)["counts"]
            break
    else:
        raise ValueError("the queue's summary printed no counts")
    known = {"AUTHOR", "ESCALATED", "CLAIMED", "LISTED", "CLOSED"}
    if set(counts) - known:
        raise ValueError("the queue has a state this page does not name: %s" % sorted(set(counts) - known))
    c = {k: int(counts.get(k, 0)) for k in known}
    total = sum(c.values())
    if not c["CLOSED"] or total == c["CLOSED"]:
        raise ValueError("the queue reads as empty")
    return {"filed": total, "closed": c["CLOSED"], "open": total - c["CLOSED"]}


def measure_counts(wf: Path) -> tuple:
    def run(cmd):
        p = subprocess.run(cmd, cwd=str(wf), capture_output=True, text=True, timeout=600)
        if p.returncode:
            raise ValueError("%s exited %d" % (" ".join(cmd[1:3]), p.returncode))
        return p.stdout
    return (parse_checks(run([sys.executable, "scripts/pre_commit_staging_check.py", "--list-checks"])),
            parse_queue(run(["bash", "scripts/cz_unowned_queue.sh", "list", "--summary"])))


NUM = r"[\d,]+"


def count_shapes(c: dict, q: dict, day: str) -> list:
    """(file, pattern, values): every number group of each pattern, in order. A pattern must be on its page exactly once."""
    f = lambda n: f"{int(n):,}"
    date = r"(\d{4}-\d\d-\d\d)"
    return [
        (PAGE_REL, r'data-scale-coherence-gate-checks="(\d+)"', [c["checks"]]),
        (PAGE_REL, r'data-scale-unowned-open="(\d+)"', [q["open"]]),
        (PAGE_REL, r'data-scale-unowned-filed="(\d+)"', [q["filed"]]),
        (PAGE_REL, r'data-scale-unowned-closed="(\d+)"', [q["closed"]]),
        (PAGE_REL, rf'<p class="ai-metric-value">({NUM})</p>\s*<p class="ai-metric-label">Pre-commit checks</p>', [f(c["checks"])]),
        (PAGE_REL, rf'<p class="ai-metric-value">({NUM})</p>\s*<p class="ai-metric-label">Findings closed</p>\s*'
                   rf'<p class="ai-metric-was">of ({NUM}) filed; ({NUM}) still open</p>', [f(q["closed"]), f(q["filed"]), f(q["open"])]),
        (PAGE_REL, rf'the pre-commit checks and findings rows were measured {date}\.', [day]),
        (PAGE_REL, rf'<th scope="row">Pre-commit checks</th><td class="ai-val">({NUM}) checks</td>', [f(c["checks"])]),
        (PAGE_REL, rf'<th scope="row">Findings</th><td class="ai-val">({NUM}) open</td><td class="ai-how">Problems that agents wrote down '
                   rf'since 2026-07-27: ({NUM}) filed, ({NUM}) closed', [f(q["open"]), f(q["filed"]), f(q["closed"])]),
        (JS_REL, rf'commits, ({NUM}) pre-commit checks', [f(c["checks"])]),
    ]


# "Each figure below carries its own measurement date: commits and warnings 2026-12-22, concurrency 2026-12-21, ...". The
# workflow repository's figure drafter regroups this sentence (one group a date, newest first), so it is read as that list
# and never by a fixed neighbor.
DATE_LIST = re.compile(r"(Each figure below carries its own measurement date: )([^.<]*?)(?=\.)")
DATED = ("pre-commit checks", "findings")
GATES = ("hard gates",)


def date_groups(page: str) -> list:
    """[(names, date)] of the measurement-date sentence. ValueError when it is not there once or reads another way."""
    found = DATE_LIST.findall(page)
    groups = [(re.split(r", | and ", names), day) for names, day in
              re.findall(r"(?:, (?:and )?)?(.+?) (\d{4}-\d\d-\d\d)(?=, |\Z)", found[0][1])] if len(found) == 1 else []
    if not groups or date_text(groups) != found[0][1] or any(sum(n in names for names, _ in groups) != 1 for n in DATED + GATES):
        raise ValueError("the measurement-date sentence was reworded; update date_groups with it")
    return groups


def date_text(groups: list) -> str:
    parts = ["%s %s" % (and_list(names), day) for names, day in groups]
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + ", and " + parts[-1]


def redate(page: str, day: str, moving: tuple = DATED) -> str:
    """The page with the `moving` names (the checks and the findings) moved to `day`, one group a date, newest first."""
    by_day = {}
    for names, was in date_groups(page):
        for n in names:
            by_day.setdefault(day if n in moving else was, []).append(n)
    text = date_text([(by_day[d], d) for d in sorted(by_day, reverse=True)])
    return DATE_LIST.sub(lambda m: m[1] + text, page)


def set_counts(texts: dict, shapes: list) -> dict:
    """The texts with every group of every shape set to its value. Raises ValueError when a shape is not there once."""
    out = dict(texts)
    for rel, pattern, values in shapes:
        found = list(re.finditer(pattern, out[rel]))
        if len(found) != 1:
            raise ValueError(f"{rel}: the shape {pattern[:70]!r} is there {len(found)} time(s), expected 1; reword it here with the page")
        m, text = found[0], out[rel]
        for i in range(len(values), 0, -1):
            text = text[:m.start(i)] + str(values[i - 1]) + text[m.end(i):]
        out[rel] = text
    return out


def write_counts(root: Path, c: dict, q: dict, day: str) -> list:
    texts = {rel: (root / rel).read_text(encoding="utf-8") for rel in (PAGE_REL, JS_REL)}
    new = set_counts(texts, count_shapes(c, q, day))
    new[PAGE_REL] = redate(new[PAGE_REL], day)
    changed = sorted(rel for rel in new if new[rel] != texts[rel])
    for rel in changed:
        (root / rel).write_text(new[rel], encoding="utf-8")
    return changed


# ---- the offline check ----------------------------------------------------------------------------------------------
def check(root: Path) -> list:
    """What the page says of itself, against itself. The rows of the table and of the explorer sum to the headline, both carry
    the headline's day, and every place that states a check or finding count states the stamp's."""
    page, js = ((root / rel).read_text(encoding="utf-8") for rel in (PAGE_REL, JS_REL))
    stamp = dict(re.findall(r'data-scale-([a-z0-9-]+)="([^"]*)"', page))
    problems = []
    n = lambda s: int(s.replace(",", ""))
    want = (n(stamp["hard-gate-deny"]), n(stamp["hard-gate-bypass"]))
    m = re.search(r'Attempts at a hard gate</th>.*?Actions of (\d+) kinds.*?through (\d{4}-\d\d-\d\d)', page)
    blocks = []
    for text, marks, row in ((page, HTML_MARKS, rf'<td class="ai-num">({NUM})</td><td class="ai-num">({NUM})</td>'),
                             (js, JS_MARKS, rf"({NUM}) blocked, ({NUM}) exception")):
        if text.count(marks[0]) != 1 or text.count(marks[1]) != 1:
            return ["a fleet-tables:gates marker pair is missing"]
        block = text[text.index(marks[0]):text.index(marks[1])]
        rows = [(n(a), n(b)) for a, b in re.findall(row, block)]
        blocks.append((block, rows))
        got = (sum(a for a, _ in rows), sum(b for _, b in rows))
        if got != want:
            problems.append(f"the rows sum to {got[0]:,} blocked and {got[1]:,} exceptions, the headline says {want[0]:,} and {want[1]:,}")
        if not m or f"through {m[2]}" not in block:
            problems.append("a table or explorer does not carry the headline's day" + (f", {m[2]}" if m else ""))
    if sorted(blocks[0][1]) != sorted(blocks[1][1]):
        problems.append("the table and the explorer do not carry the same rows")
    kinds = re.search(r"Kinds of hard gate</span><span class=\"b4-stat__val\">(\d+) on", blocks[1][0])
    if not m or not kinds or kinds[1] != m[1]:
        problems.append("the explorer's kinds of hard gate differ from the headline row's")
    # The counts: read each shape's own numbers back and set the stamp's in their place. Any change is a disagreement.
    days = {day for names, day in date_groups(page) if set(names) & set(DATED)}
    if len(days) != 1:
        problems.append("the check and finding counts carry two dates")
    c = {"checks": n(stamp["coherence-gate-checks"])}
    q = {"open": n(stamp["unowned-open"]), "filed": n(stamp["unowned-filed"]), "closed": n(stamp["unowned-closed"])}
    if q["filed"] - q["closed"] != q["open"]:
        problems.append("the counts of findings do not add up")
    for rel, pattern, values in count_shapes(c, q, max(days)):
        found = re.findall(pattern, page if rel == PAGE_REL else js)
        if len(found) != 1:
            problems.append(f"{rel}: the shape {pattern[:70]!r} is there {len(found)} time(s), expected 1")
        elif [str(v) for v in values] != list(found[0] if isinstance(found[0], tuple) else (found[0],)):
            problems.append(f"{rel}: says {found[0]}, the page's stamp and dates give {[str(v) for v in values]}")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="the default")
    mode.add_argument("--write-counts", action="store_true", help="measure the checks and the findings and write them")
    ap.add_argument("--quiet", action="store_true", help="print only on failure")
    ap.add_argument("--root", type=Path, default=ROOT)
    a = ap.parse_args(argv)
    try:
        if a.write_counts:
            wf = Path(os.environ.get("CZ_WORKFLOW_REPO", "/Users/zach/Tokenization_Systems_Website"))
            c, q = measure_counts(wf)
            changed = write_counts(a.root, c, q, dt.datetime.now(ZoneInfo("America/New_York")).date().isoformat())
            print("render_fleet_tables: %d checks, %d findings filed, %d closed; %s" % (
                c["checks"], q["filed"], q["closed"], "wrote " + ", ".join(changed) if changed else "already up to date"))
        problems = check(a.root)
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as e:
        print(f"render_fleet_tables: could not run: {e}", file=sys.stderr)
        return 2
    for p in problems:
        print("render_fleet_tables: " + p)
    if not problems and not a.quiet:
        print("render_fleet_tables: OK. The rows sum to the headline, and every check and finding count agrees.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
