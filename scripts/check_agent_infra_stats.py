#!/usr/bin/env python3
"""check_agent_infra_stats.py: keep the homepage's agent-infrastructure gate
figures in agreement with the agent-infrastructure page.

Why this exists
---------------
The hard-gate figures (attempts that reached an armed gate, how many were
stopped, how many were overridden) appear on two served pages: the
agent-infrastructure page, whose figures are regenerated from their producers
at each revision, and the homepage section #agent-infrastructure-home, which
carries the same three numbers in hand-written prose with no marker and no
render step. On 2026-08-25 the homepage was found still saying 287 attempts
with 245 stopped while the regenerated page said 296 and 254. This checker is
the recurrence guard for that drift class, in the same spirit as
check_letter_count.py (letter count) and check_home_stats.py (hero tiles).

Source of truth
---------------
The agent-infrastructure page (agent-infrastructure/index.html): its figures
come from rerun producers, never retyped, per the page's own method note. The
homepage must follow it. This check does not know the true fleet values; it
only enforces that the two pages agree with each other and that each page is
internally consistent (stopped plus overridden equals attempts).

What it checks
--------------
1. Homepage sentence: "Across N measured attempts ... stopped the action in
   S cases. In the other O, ...".
2. Agent-infrastructure callout: "S of N" (ai-callout-stat) with "the other O
   cases" in the adjacent sentence.
3. Agent-infrastructure scale metric: value N with "S stopped; O overridden".
4. Agent-infrastructure method table: "S refused, O overridden".
All extracted (N, S, O) triples must be identical, and S + O must equal N.
5. The override ratio on every page that states it ("held in about X of every Y
   attempts", "refused the prohibited action X times in Y") is a
   floor the figures bear out: X is Y - 1 and O * Y is at most N. Nothing read it
   before 2026-11-22, when 52 overrides at that day's attempts would have made the
   published "399 of every 400" false with every check passing.

Exit codes (pre-push layer-6 contract; see scripts/hooks/pre-push)
------------------------------------------------------------------
0  all mentions agree and are internally consistent
1  real drift: the pages disagree, or S + O != N   (blocks push / deploy)
2  guard error: a page or pattern could not be read, e.g. the prose was
   reworded; not blocking. Update the patterns here when the wording changes.

Usage
-----
    python3 scripts/check_agent_infra_stats.py           # report; exit per above
    python3 scripts/check_agent_infra_stats.py --quiet   # print only on failure
    python3 scripts/check_agent_infra_stats.py --root DIR   # check another copy of the site
"""
import argparse
import os
import re
import subprocess
import sys

HOME = "index.html"
AI = os.path.join("agent-infrastructure", "index.html")

# Each entry: (path, label, regex, mapper) where mapper turns the match groups
# into a dict with any of n / s / o. Patterns are deliberately few and anchored
# to distinctive wording; a rewording surfaces as exit 2, not a silent pass.
PATTERNS = [
    (HOME, "homepage gate sentence",
     # "stopped the action" was the only accepted verb until 2026-09-10, when the
     # live homepage was found reading "refused the action". Both are accepted now:
     # the verb is editorial, the three figures are what this guard exists to hold.
     re.compile(r"Across\s+(\d[\d,]*)\s+measured\s+attempts[^.]*?(?:stopped|refused)\s+the\s+action\s+in\s+(\d[\d,]*)\s+cases\.\s*In\s+the\s+other\s+(\d[\d,]*)", re.I | re.S),
     lambda g: {"n": g[0], "s": g[1], "o": g[2]}),
    (AI, "callout S of N",
     re.compile(r'ai-callout-stat">\s*(\d[\d,]*)\s+of\s+(\d[\d,]*)\s*<', re.I),
     lambda g: {"s": g[0], "n": g[1]}),
    (AI, "callout override sentence",
     re.compile(r"In\s+the\s+other\s+(\d[\d,]*)\s+cases,\s+the\s+agent\s+used\s+the\s+documented\s+override", re.I),
     lambda g: {"o": g[0]}),
    (AI, "scale metric",
     re.compile(r'ai-metric-value">\s*(\d[\d,]*)\s*</p>\s*<p class="ai-metric-label">Actions reached a hard gate</p>\s*<p class="ai-metric-was">\s*(\d[\d,]*)\s+stopped;\s+(\d[\d,]*)\s+overridden', re.I),
     lambda g: {"n": g[0], "s": g[1], "o": g[2]}),
    (AI, "method table row",
     re.compile(r"(\d[\d,]*)\s+refused,\s+(\d[\d,]*)\s+overridden\s+with\s+the\s+documented\s+escape", re.I),
     lambda g: {"s": g[0], "o": g[1]}),
    (AI, "data-scale-hard-gate attributes",
     re.compile(r'data-scale-hard-gate-deny="(\d[\d,]*)"\s+data-scale-hard-gate-bypass="(\d[\d,]*)"', re.I),
     lambda g: {"s": g[0], "o": g[1]}),
    ("frameworks/index.html", "frameworks CLII-AI paragraph",
     re.compile(r"armed\s+hard\s+gates\s+refused\s+the\s+prohibited\s+action\s+\d+\s+times\s+in\s+\d+\s*\(\s*(\d[\d,]*)\s+of\s+(\d[\d,]*)\s+attempts", re.I),
     lambda g: {"s": g[0], "n": g[1]}),
]


HELD_RATIO = r"(?:held|holding)\s+in\s+about\s+(\d[\d,]*)\s+of\s+every\s+(\d[\d,]*)"


def repo_root():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    for cwd in (os.getcwd(), script_dir):
        try:
            out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                                 capture_output=True, text=True, cwd=cwd)
            if out.returncode == 0 and out.stdout.strip():
                root = out.stdout.strip()
                if os.path.isfile(os.path.join(root, AI)):
                    return root
        except Exception:
            pass
    return os.path.dirname(script_dir)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--root", help="the site root to check (default: this checkout)")
    args = ap.parse_args()

    root = args.root or repo_root()
    texts = {}
    for path in (HOME, AI, "frameworks/index.html"):
        full = os.path.join(root, path)
        if not os.path.isfile(full):
            print(f"check_agent_infra_stats: WARN cannot read {path}; guard did not run.")
            return 2
        with open(full, encoding="utf-8", errors="replace") as fh:
            texts[path] = fh.read()

    # SENTINEL. This asks "is there still a homepage section to keep in sync?", and
    # its answer decides between a real comparison and a clean no-op, so a sentinel
    # that names something the page does not contain turns this guard OFF silently.
    # That is what happened: it looked for the id "agent-infrastructure-home", the
    # section has been id="agent" for as long as the readout has existed, and so this
    # branch was taken on every run. The guard was built after the 2026-08-25 incident
    # where the homepage sat stale at 287 attempts, and it had never once compared a
    # figure. Found 2026-09-10 while landing an edit to that very section.
    if 'id="agent"' not in texts[HOME]:
        # The homepage section was removed entirely; nothing to keep in sync.
        if not args.quiet:
            print("check_agent_infra_stats: homepage carries no agent-infrastructure section; OK.")
        return 0

    found = []  # (label, {n/s/o: int})
    for path, label, rx, mapper in PATTERNS:
        m = rx.search(texts[path])
        if not m:
            print(f"check_agent_infra_stats: WARN pattern not found ({label} in {path}). "
                  "The prose was likely reworded; update PATTERNS in this script. Guard did not run.")
            return 2
        vals = {k: int(v.replace(",", "")) for k, v in mapper(m.groups()).items()}
        found.append((label, vals))

    ref = {}
    drift = []
    for label, vals in found:
        for k, v in vals.items():
            if k in ref and ref[k][1] != v:
                drift.append(f"{k.upper()}: {label} says {v} but {ref[k][0]} says {ref[k][1]}")
            else:
                ref.setdefault(k, (label, v))
    n, s, o = ref.get("n", (None, None))[1], ref.get("s", (None, None))[1], ref.get("o", (None, None))[1]
    if not drift and None not in (n, s, o) and s + o != n:
        drift.append(f"internal arithmetic: stopped {s} plus overridden {o} is {s + o}, not attempts {n}")
    # The override ratio, published as a floor. update_site_metrics.py writes it from the same figures
    # (override_ratio), and this refuses a sentence the figures no longer bear out.
    if not drift and None not in (n, o):
        # "299 times in 300" is the same floor in other words, on the agent page's comparison row and the frameworks page.
        # The writer left it at 399 times in 400 on 2026-12-04, beside figures that gave 299 in 300, and nothing read it.
        times_in = r"refused\s+the\s+prohibited\s+action\s+(?:<a\b[^>]*>)?(\d[\d,]*)\s+times\s+in\s+(\d[\d,]*)"
        for path, pattern in ((HOME, HELD_RATIO), (AI, HELD_RATIO), (AI, times_in), ("frameworks/index.html", times_in)):
            hits = list(re.finditer(pattern, texts[path]))
            if pattern is times_in and not hits:
                print(f"check_agent_infra_stats: WARN pattern not found (the ratio stated as X times in Y, in {path}). "
                      "The prose was likely reworded; update this script. Guard did not run.")
                return 2
            for m in hits:
                x, y = int(m.group(1).replace(",", "")), int(m.group(2).replace(",", ""))
                if x != y - 1 or o * y > n:
                    one = f"one in {n / o:.1f}" if o else "none"
                    drift.append(f"OVERRIDE RATIO: {path} says the gates held in {x} of {y} attempts, but {o} "
                                 f"overrides in {n} attempts is {one} (the sentence must be a floor: X = Y - 1, O * Y <= N)")

    # The agent page's headline strip states the same ratio in short form ("X in Y" over "attempts at a hard gate
    # stopped"). It read 299 in 300 for a week after the body moved to 399 of every 400 (the 2026-11-21 figures),
    # because nothing wrote or read it: both are valid floors, so the floor test alone could not see the split.
    # It must equal the body's own ratio. Found 2026-11-29 (Claude Code pid 1139).
    if not drift and None not in (n, o):
        body = [(int(a.replace(",", "")), int(b.replace(",", ""))) for a, b in
                re.findall(r"held\s+in\s+about\s+(\d[\d,]*)\s+of\s+every\s+(\d[\d,]*)", texts[AI])]
        heads = re.findall(r"<strong>\s*(\d[\d,]*)\s+in\s+(\d[\d,]*)\s*</strong>\s*<span>\s*attempts\s+at\s+a\s+hard\s+gate\s+stopped",
                           texts[AI])
        if not heads:
            print("check_agent_infra_stats: WARN pattern not found (headline ratio in the proof strip of "
                  f"{AI}). The prose was likely reworded; update this script. Guard did not run.")
            return 2
        for a, b in heads:
            x, y = int(a.replace(",", "")), int(b.replace(",", ""))
            if body and (x, y) != body[0]:
                drift.append(f"HEADLINE RATIO: {AI} headline strip says {x} in {y}, but its body says the gates held "
                             f"in about {body[0][0]} of every {body[0][1]}")
            elif x != y - 1 or o * y > n:
                drift.append(f"HEADLINE RATIO: {AI} headline strip says {x} in {y}, which {o} overrides in {n} "
                             "attempts do not bear out (X = Y - 1, O * Y <= N)")

    if drift:
        print("check_agent_infra_stats: DRIFT between the homepage gate figures and the "
              "agent-infrastructure page (its figures are regenerated from producers; the homepage must follow):")
        for d in drift:
            print(f"  - {d}")
        return 1

    # Structural guard for .ai-table responsive cards (<=1023px):
    # 1. Every <table class="ai-table ..."> on agent-infrastructure/index.html must carry
    #    a modifier class with matching td:nth-of-type(N)::before rules in styles.css
    #    so hiding <thead> below 1024px never leaves a table without column labels.
    # 2. .agent-infra-page .ai-table tbody td must not use display:grid, which splits
    #    inline children (<a>, <em>, <code>, <span>) into separate grid items.
    css_path = os.path.join(root, "styles.css")
    if os.path.isfile(css_path):
        with open(css_path, encoding="utf-8", errors="replace") as fh:
            css_text = fh.read()
        if re.search(r"\.agent-infra-page\s+\.ai-table\s+tbody\s+td\s*\{[^}]*display\s*:\s*grid", css_text, re.S):
            print("check_agent_infra_stats: FAIL .agent-infra-page .ai-table tbody td uses display:grid in styles.css, "
                  "which splits inline <a>/<em>/<span> elements into separate grid cells.")
            return 1
        for tbl_m in re.finditer(r'<table\s+class="([^"]*\bai-table\b[^"]*)"', texts[AI]):
            classes = tbl_m.group(1).split()
            mods = [c for c in classes if c.startswith("ai-table--") and c != "ai-table--effectiveness"]
            if not mods:
                print(f'check_agent_infra_stats: FAIL bare <table class="{tbl_m.group(1)}"> in {AI} '
                      "is missing an ai-table--* modifier class for mobile td::before column labels.")
                return 1
            if not any(f".{mod} td:nth-of-type(1)::before" in css_text for mod in mods):
                print(f'check_agent_infra_stats: FAIL <table class="{tbl_m.group(1)}"> in {AI} '
                      "has no matching .ai-table--* td:nth-of-type(1)::before rule in styles.css.")
                return 1

    if not args.quiet:
        print(f"check_agent_infra_stats: OK. attempts={n} stopped={s} overridden={o} "
              f"agree across {len(found)} mention(s) on both pages, and all .ai-table cards are intact.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
