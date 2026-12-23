#!/usr/bin/env python3
"""update_site_metrics.py: automated metrics reporting and site updating for tokenization.systems.

Collects live measurements across the fleet and research registries, compares them against
every served HTML page, JSON dataset, and shipped resume in the repository, prints a
structured status report (or JSON), and optionally updates all site surfaces in place.

Metrics tracked and synchronized:
  1. Fleet commits & 3-day/1-day interactive chart (`agent-infrastructure/commits-per-3-days.*`,
     `agent-infrastructure/index.html`, `resume/**/index.html`, `README.md`, `sitemap.xml`)
  2. Fleet advisory warnings (`advisory_firings`, `advisory_classes`, `advisory_span_days`
     summed across every fleet host on `agent-infrastructure/index.html` and `resume/**/index.html`)
  3. Fleet hard-gate refusals & overrides (`attempts`, `stopped`, `overridden`, `armed_classes`,
     progress-bar width, the number of machines the sentences name, and measurement dates across `index.html`, `agent-infrastructure/index.html`,
     and `frameworks/index.html`), read from the workflow repo's
     `scripts/advisory_effectiveness_fleet.py refusals --through <last closed UTC day> --json`: every
     fleet machine, test-harness rows out. When that producer refuses, the row reads UNMEASURED and --write
     leaves those surfaces alone; the page's own figures are never read back in place of a measurement.
     The per-class table, its explorer in `script.js`, and the counts of pre-commit checks and ownerless
     findings are written by `scripts/render_fleet_tables.py` in the same run.
  4. USPTO patent portfolio (`41` applications across `31` families and `6` problem areas on
     `patents/index.html`, `patents/patents.json`, `index.html`, `resume/**/index.html`)
  5. Federal comment letters, dockets, agencies & recommendations (`letters/**`,
     `trackers/genius-act/**`, `scripts/letters_registry.json`, and all site count mentions)
  6. Published SSRN papers (`9` papers across `papers/**/index.html`) & Notes (`notes/**`)
  7. Homepage hero stats (`scripts/program_stats.json` -> `index.html`). The months of on-chain data are counted from
     the weekly series by `scripts/measure_onchain_months.py`; the other tiles are kept by hand from their papers.

Usage:
  python3 scripts/update_site_metrics.py                  # Print live metrics & drift report
  python3 scripts/update_site_metrics.py --json           # Emit machine-readable JSON report
  python3 scripts/update_site_metrics.py --check          # Exit 1 if any surface has drifted
  python3 scripts/update_site_metrics.py --write          # Update all site surfaces & verify
  python3 scripts/update_site_metrics.py --write --sync-fleet   # Sync peer host over SSH first
  python3 scripts/update_site_metrics.py --write --with-resumes # Also refresh shipped DOCX/PDFs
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

ROOT = Path(__file__).resolve().parent.parent
WF_REPO = Path(os.environ.get("CZ_WORKFLOW_REPO", "/Users/zach/Tokenization_Systems_Website"))
STATE_DIR = Path(os.path.expanduser(os.environ.get("CZ_STATE_DIR", "~/.local/state/cryptozach")))
ADV_STORE = STATE_DIR / "advisory_host_tables"

MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]

sys.path.insert(0, str(ROOT / "scripts"))
import check_letter_count as clc  # noqa: E402
import check_paper_count as cpc  # noqa: E402
import check_patent_count as cpat  # noqa: E402
import check_scale_figures as csf  # noqa: E402
import render_commit_chart as rcc  # noqa: E402
import render_fleet_tables as rft  # noqa: E402
import sync_script_js_figures as sjf  # noqa: E402


def fmt_human_date(iso_date: str) -> str:
    d = dt.date.fromisoformat(iso_date[:10])
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def last_closed_utc_day(now: "dt.datetime | None" = None) -> str:
    """The last UTC day that has ended. The producer refuses a --through day that has not."""
    now = now or dt.datetime.now(dt.timezone.utc)
    return (now.date() - dt.timedelta(days=1)).isoformat()


# THE MACHINE COUNT IS MEASURED, NOT TYPED (2026-12-17). The hard-gate sentences named "both of the fleet's machines"
# as a literal while the producer summed every host table it holds, and a third host's log began on 2026-12-11: the
# figure through 2026-12-13 (27,570 of 27,649) already carried 284 of that host's refusals under a two-machine label.
# The label is now written from the hosts the producer summed whose log had begun by the cutoff day, and the patterns
# accept any label written before, so a host joining or leaving relabels every sentence together with its figure.
MACHINES_LONG = r"(?:both|all\s+(?:[a-z]+|\d+))\s+of\s+the\s+fleet's\s+machines"
MACHINES_SHORT = r"(?:both|all\s+(?:[a-z]+|\d+))\s+machines"
_MACHINE_WORDS = {3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}


def measured_machines(hosts, cutoff: str) -> "int | None":
    """How many machines a figure through `cutoff` covers: the producer's hosts whose log had begun by the end of that
    day (a host with no first_ts counts). None when the producer named no host."""
    rows = [h for h in (hosts or []) if isinstance(h, dict)]
    if not rows:
        return None
    return sum(1 for h in rows if not h.get("first_ts") or str(h["first_ts"])[:10] <= cutoff)


def machines_label(n, short: bool = False) -> "str | None":
    """The label a hard-gate sentence carries for n machines, or None (the sentence keeps its own) below two."""
    if not isinstance(n, int) or isinstance(n, bool) or n < 2:
        return None
    if n == 2:
        return "both machines" if short else "both of the fleet's machines"
    word = _MACHINE_WORDS.get(n, str(n))
    return ("all %s machines" if short else "all %s of the fleet's machines") % word


def measure_hard_gates(sync_ssh: bool = False, through: "str | None" = None) -> dict:
    """Hard-gate attempts, refusals and overrides over every fleet machine, from the workflow repo's producer.

    `advisory_effectiveness_fleet.py refusals --through <day> --json` sums every host's table with the rows a test
    harness wrote taken OUT of the figure (and counted beside it), and the rows that are exactly a probe string an
    operator could also have typed kept IN (and counted beside it), under
    handoff/decisions/reflect-log-fixture-rows-purge-or-filter.md in the workflow repo. It fails closed: a missing,
    stale or unreadable host table is exit 3 with nothing on stdout. So does this function. A refusal comes back as
    source "refused" with the producer's reason, and the page's own figures are never read back in its place. The
    site_fallback it replaces compared the page with itself, and the raw count before it published 312 refusals and
    16 overrides a harness wrote (card publish-corrected-hard-gate-figures-2026-11-06, PUBLISH-BOTH-MACHINES)."""
    through = through or last_closed_utc_day()
    fleet_script = WF_REPO / "scripts" / "advisory_effectiveness_fleet.py"
    if not fleet_script.is_file():
        return {"source": "refused", "cutoff_date": through, "reason": f"{fleet_script} is not present"}
    try:
        if sync_ssh:
            subprocess.run(
                [sys.executable, str(fleet_script), "sync"],
                cwd=str(WF_REPO), capture_output=True, text=True, timeout=180,
            )
        p = subprocess.run(
            [sys.executable, str(fleet_script), "refusals", "--through", through, "--json"],
            cwd=str(WF_REPO), capture_output=True, text=True, timeout=900,
        )
    except subprocess.TimeoutExpired as e:
        return {"source": "refused", "cutoff_date": through,
                "reason": "the producer's %s step ran past its bound" % ("sync" if "sync" in (e.cmd or []) else "refusals")}
    if p.returncode != 0 or not p.stdout.strip():
        why = (p.stderr or "").strip().splitlines()
        return {
            "source": "refused", "cutoff_date": through,
            "reason": f"exit {p.returncode}: {why[-1][:300] if why else 'no reason printed'}",
        }
    try:
        doc = json.loads(p.stdout)
        refused, overridden, attempts = int(doc["refused"]), int(doc["overridden"]), int(doc["attempts"])
        classes = list(doc["classes"])
    except (ValueError, KeyError, TypeError) as e:
        return {"source": "refused", "cutoff_date": through, "reason": f"unreadable producer output: {e}"}
    if attempts != refused + overridden:
        return {
            "source": "refused", "cutoff_date": through,
            "reason": f"attempts {attempts} is not refused {refused} plus overridden {overridden}",
        }
    return {
        "source": "fleet_producer",
        "cutoff_date": str(doc.get("through") or through)[:10],
        "attempts": attempts,
        "stopped": refused,
        "overridden": overridden,
        "armed_classes": len(classes),
        "bar_pct": round(refused / attempts * 100.0, 1) if attempts else 0.0,
        "harness": doc.get("harness") or {},
        "flagged": doc.get("ambiguous") or {},
        "raw": doc.get("raw") or {},
        "classes": classes,
        "hosts": [h.get("host") for h in (doc.get("hosts") or []) if isinstance(h, dict)],
        "log_starts": sorted(str(h["first_ts"])[:10] for h in (doc.get("hosts") or [])
                             if isinstance(h, dict) and h.get("first_ts") and str(h["first_ts"])[:10] <= through),
        "machines": measured_machines(doc.get("hosts"), str(doc.get("through") or through)[:10]),
    }


def hard_gate_live_text(gate: dict) -> str:
    """The report's live column for the hard-gate row: the figure, or why there is none."""
    if gate.get("source") != "fleet_producer":
        return f"UNMEASURED: the producer refused through {gate.get('cutoff_date')} ({gate.get('reason')})"
    h = gate.get("harness") or {}
    return (
        f"{gate['stopped']:,} / {gate['attempts']:,} ({gate['overridden']} overridden, {gate['bar_pct']:.1f}%, "
        f"through {gate['cutoff_date']}; harness rows out: {h.get('refused', 0)} refused, {h.get('overridden', 0)} overridden)"
    )


def read_site_hard_gates() -> dict:
    ai_raw = (ROOT / "agent-infrastructure" / "index.html").read_text(encoding="utf-8")
    home_raw = (ROOT / "index.html").read_text(encoding="utf-8")
    fw_raw = (ROOT / "frameworks" / "index.html").read_text(encoding="utf-8")

    m_ai = re.search(
        r'ai-metric-value">\s*(\d[\d,]*)\s*</p>\s*<p class="ai-metric-label">Actions reached a hard gate</p>\s*<p class="ai-metric-was">\s*(\d[\d,]*)\s+stopped;\s+(\d[\d,]*)\s+overridden',
        ai_raw, re.I,
    )
    m_date = re.search(
        r"(?:Hard refusals|Attempts at a hard gate)</th><td class=\"ai-val\">\d[\d,]*</td><td class=\"ai-how\">[^<]*?through\s+(\d{4}-\d{2}-\d{2})",
        ai_raw, re.I,
    )
    m_home = re.search(
        r"Across\s+(\d[\d,]*)\s+measured\s+attempts[^.]*?through\s+(\d+\s+[A-Za-z]+\s+\d{4}),\s+the\s+system\s+(?:stopped|refused)\s+the\s+action\s+in\s+(\d[\d,]*)\s+cases\.\s*In\s+the\s+other\s+(\d[\d,]*)",
        home_raw, re.I | re.S,
    )
    m_fw = re.search(
        r"armed\s+hard\s+gates\s+refused\s+the\s+prohibited\s+action\s+\d+\s+times\s+in\s+\d+\s*\(\s*(\d[\d,]*)\s+of\s+(\d[\d,]*)\s+attempts",
        fw_raw, re.I,
    )
    attempts = int(m_ai.group(1).replace(",", "")) if m_ai else 0
    stopped = int(m_ai.group(2).replace(",", "")) if m_ai else 0
    overridden = int(m_ai.group(3).replace(",", "")) if m_ai else 0
    home_attempts = int(m_home.group(1).replace(",", "")) if m_home else 0
    home_stopped = int(m_home.group(3).replace(",", "")) if m_home else 0
    home_overridden = int(m_home.group(4).replace(",", "")) if m_home else 0
    fw_stopped = int(m_fw.group(1).replace(",", "")) if m_fw else 0
    fw_attempts = int(m_fw.group(2).replace(",", "")) if m_fw else 0

    return {
        "attempts": attempts,
        "stopped": stopped,
        "overridden": overridden,
        "date_iso": m_date.group(1) if m_date else "2026-10-23",
        "home_agree": (home_attempts, home_stopped, home_overridden) == (attempts, stopped, overridden),
        "fw_agree": (fw_attempts, fw_stopped) == (attempts, stopped),
    }


def measure_advisory_fleet(sync_ssh: bool = False) -> dict:
    """Read fleet advisory firings, classes, and span days from advisory_effectiveness_fleet.py."""
    fleet_script = WF_REPO / "scripts" / "advisory_effectiveness_fleet.py"
    if fleet_script.is_file():
        if sync_ssh:
            subprocess.run(
                [sys.executable, str(fleet_script), "sync"],
                cwd=str(WF_REPO), capture_output=True, text=True, timeout=180,
            )
        flag_order = (
            [["--json"], ["--stored-only", "--max-age-hours", "720", "--json"]]
            if sync_ssh
            else [["--stored-only", "--max-age-hours", "720", "--json"], ["--json"]]
        )
        for flags in flag_order:
            p = subprocess.run(
                [sys.executable, str(fleet_script)] + flags,
                cwd=str(WF_REPO), capture_output=True, text=True, timeout=120,
            )
            if p.returncode == 0 and p.stdout.strip():
                doc = json.loads(p.stdout)
                rows = int(doc["rows"])
                classes = len(doc["classes"])
                span_days = int(float(doc["span_days"]))
                last_ts = str(doc.get("last_ts") or "")[:10]
                return {
                    "source": "fleet_tables",
                    "firings": rows,
                    "firings_floor": (rows // 1000) * 1000,
                    "classes": classes,
                    "span_days": span_days,
                    "last_date": last_ts or dt.date.today().isoformat(),
                }
    ai_raw = (ROOT / "agent-infrastructure" / "index.html").read_text(encoding="utf-8")
    stamp = dict(re.findall(r'data-scale-([a-z0-9-]+)="([^"]*)"', ai_raw))
    firings = int(stamp.get("advisory-firings", "61805"))
    return {
        "source": "site_stamp",
        "firings": firings,
        "firings_floor": (firings // 1000) * 1000,
        "classes": int(stamp.get("advisory-classes", "37")),
        "span_days": int(stamp.get("advisory-span-days", "105")),
        "last_date": "2026-10-23",
    }


RATIO_DENOMINATORS = (10, 20, 50, 100, 200, 300, 400, 500, 1000)


def override_ratio(attempts: int, overridden: int) -> "tuple[int, int] | None":
    """The published "held in about X of every Y attempts", as (X, Y).

    Y is the largest clean denominator with at most one override per Y attempts, so the sentence is a floor and never
    reads a higher hold than the one measured: 47 overrides in 20,776 attempts (one in 442) reads 399 of every 400, and
    52 in 20,781 (one in 399.6) reads 299 of every 300. None when more than one attempt in ten was overridden, where no
    sentence of this shape is true. The sentences are then left as they are and check_agent_infra_stats.py refuses them.
    """
    if overridden <= 0:
        y = RATIO_DENOMINATORS[-1]
    else:
        fits = [d for d in RATIO_DENOMINATORS if d * overridden <= attempts]
        if not fits:
            return None
        y = fits[-1]
    return y - 1, y


def apply_hard_gate_updates(gate: dict) -> list[str]:
    """Update hard-gate refusal numbers and dates across index.html, agent-infrastructure/index.html, and frameworks/index.html."""
    changed = []
    attempts_s = f"{gate['attempts']:,}"
    stopped_s = f"{gate['stopped']:,}"
    overridden_s = f"{gate['overridden']:,}"
    bar_s = f"{gate['bar_pct']:.1f}%"
    date_iso = gate["cutoff_date"]
    date_human = fmt_human_date(date_iso)
    long_label = machines_label(gate.get("machines"))
    short_label = machines_label(gate.get("machines"), short=True)

    def label(m, short=False):
        """The measured machine label, or the sentence's own when the measurement does not say how many."""
        return (short_label if short else long_label) or m["lab"]

    # 1. index.html
    home_path = ROOT / "index.html"
    home_orig = home_path.read_text(encoding="utf-8")
    home_new = re.sub(
        r'(<div class="plate plate--bolted readout">\s*<div class="num">)\d[\d,]*<i>\s*/\s*\d[\d,]*</i>(</div>\s*<div class="meta">\s*<span class="label">[^<]+</span>\s*<div class="bar"><i style="width:)[0-9.]+%("></i></div>)',
        rf"\g<1>{stopped_s}<i> / {attempts_s}</i>\g<2>{bar_s}\g<3>",
        home_orig,
    )
    home_new = re.sub(
        r"(?P<a>Across\s+)\d[\d,]*(?P<b>\s+measured\s+attempts\s+that\s+reached\s+one\s+of\s+these\s+gates\s+on\s+)"
        r"(?P<lab>" + MACHINES_LONG + r")(?P<c>,\s+through\s+)\d+\s+[A-Za-z]+\s+\d{4}"
        r"(?P<d>,\s+the\s+system\s+(?:stopped|refused)\s+the\s+action\s+in\s+)\d[\d,]*"
        r"(?P<e>\s+cases\.\s*In\s+the\s+other\s+)\d[\d,]*(?P<f>,\s+the\s+agent\s+used\s+the\s+documented\s+override)",
        lambda m: (m["a"] + attempts_s + m["b"] + label(m) + m["c"] + date_human + m["d"] + stopped_s + m["e"]
                   + overridden_s + m["f"]),
        home_new,
    )
    ratio = override_ratio(gate["attempts"], gate["overridden"])
    # The agent page's comparison row and the frameworks page carry the same floor as "refused the prohibited action 299
    # times in 300". Until 2026-12-22 the writer kept those words as they were and moved only the counts beside them.
    times = f"{ratio[0]} times in {ratio[1]}" if ratio else None
    if ratio is None:
        print(f"   The override-ratio sentences were left as they were: {gate['overridden']:,} overrides in "
              f"{gate['attempts']:,} attempts fit no 'about X of every Y' floor, and check_agent_infra_stats.py refuses them.")
    else:
        home_new = re.sub(r"(holding in about )\d+ of every \d+( attempts)",
                          rf"\g<1>{ratio[0]} of every {ratio[1]}\g<2>", home_new)
    if home_new != home_orig:
        home_path.write_text(home_new, encoding="utf-8")
        changed.append("index.html")

    # 2. agent-infrastructure/index.html
    ai_path = ROOT / "agent-infrastructure" / "index.html"
    ai_orig = ai_path.read_text(encoding="utf-8")
    ai_new = re.sub(
        r'(data-scale-hard-gate-deny=")\d+("\s+data-scale-hard-gate-bypass=")\d+(")',
        rf"\g<1>{gate['stopped']}\g<2>{gate['overridden']}\g<3>",
        ai_orig,
    )
    ai_new = re.sub(
        r'(<p class="ai-metric-value">)\d[\d,]*(</p>\s*<p class="ai-metric-label">Actions reached a hard gate</p>\s*<p class="ai-metric-was">)\d[\d,]*(\s+stopped;\s+)\d[\d,]*(\s+overridden</p>)',
        rf"\g<1>{attempts_s}\g<2>{stopped_s}\g<3>{overridden_s}\g<4>",
        ai_new,
    )
    ai_new = re.sub(
        r"((?:the hard-gate figures are from|, hard gates) )\d{4}-\d{2}-\d{2}",
        rf"\g<1>{date_iso}",
        ai_new,
    )
    ai_new = re.sub(
        r"(?P<a>the (?:hard-refusal|hard-gate attempts) row was measured )\d{4}-\d{2}-\d{2}(?P<b> over )"
        r"(?P<lab>" + MACHINES_SHORT + r")",
        lambda m: m["a"] + date_iso + m["b"] + label(m, short=True),
        ai_new,
    )
    ai_new = re.sub(
        r'(?P<a><tr><th scope="row">(?:Hard refusals|Attempts at a hard gate)</th><td class="ai-val">)\d[\d,]*'
        r'(?P<b></td><td class="ai-how">Calls that reached an armed gate across the )\d+(?P<c> classes that carry one, on )'
        r"(?P<lab>" + MACHINES_LONG + r")(?P<d>, through )\d{4}-\d{2}-\d{2}(?P<e>\.\s*)\d[\d,]*(?P<f>\s+refused,\s+)"
        r"\d[\d,]*(?P<g>\s+overridden with the documented escape)",
        lambda m: (m["a"] + attempts_s + m["b"] + str(gate["armed_classes"]) + m["c"] + label(m) + m["d"] + date_iso
                   + m["e"] + stopped_s + m["f"] + overridden_s + m["g"]),
        ai_new,
    )
    ai_new = re.sub(
        r'(?P<a><p class="ai-callout-stat">)\d[\d,]*\s+of\s+\d[\d,]*'
        r'(?P<b></p>\s*<p(?: class="ai-callout-text")?>actions stopped at a hard gate, on )'
        r"(?P<lab>" + MACHINES_LONG + r")(?P<c> through )\d+\s+[A-Za-z]+\s+\d{4}(?P<d>\.\s*In the other )\d[\d,]*"
        r"(?P<e>\s+cases,\s+the agent used the documented override)",
        lambda m: (m["a"] + f"{stopped_s} of {attempts_s}" + m["b"] + label(m) + m["c"] + date_human + m["d"]
                   + overridden_s + m["e"]),
        ai_new,
    )
    ai_new = re.sub(
        r'(?P<a>armed hard gates that refused the prohibited action <a href="#armed">)(?P<times>\d+ times in \d+)(?P<a2></a> \()\d[\d,]*'
        r"(?P<b>\s+of\s+)\d[\d,]*(?P<c>\s+attempts across )(?P<lab>" + MACHINES_SHORT + r")(?P<d> through )"
        r"\d+\s+[A-Za-z]+\s+\d{4}(?P<e>\))",
        lambda m: (m["a"] + (times or m["times"]) + m["a2"] + stopped_s + m["b"] + attempts_s + m["c"]
                   + label(m, short=True) + m["d"] + date_human + m["e"]),
        ai_new,
    )
    if ratio is not None:
        ai_new = re.sub(r"(held in about )\d+ of every \d+( measured attempts)",
                        rf"\g<1>{ratio[0]} of every {ratio[1]}\g<2>", ai_new)
        # The headline strip carries the same ratio ("399 in 400"); check_agent_infra_stats.py holds it to the body.
        ai_new = re.sub(r"(<strong>)\d+ in \d+(</strong><span>attempts at a hard gate stopped</span>)",
                        rf"\g<1>{ratio[0]} in {ratio[1]}\g<2>", ai_new)
    if ai_new != ai_orig:
        ai_path.write_text(ai_new, encoding="utf-8")
        changed.append("agent-infrastructure/index.html")

    # 3. frameworks/index.html
    fw_path = ROOT / "frameworks" / "index.html"
    fw_orig = fw_path.read_text(encoding="utf-8")
    fw_new = re.sub(
        r"(?P<a>armed hard gates refused the prohibited action )(?P<times>\d+ times in \d+)(?P<a2> \()\d[\d,]*(?P<b>\s+of\s+)\d[\d,]*"
        r"(?P<c>\s+attempts across )(?P<lab>" + MACHINES_SHORT + r")(?P<d>\))",
        lambda m: (m["a"] + (times or m["times"]) + m["a2"] + stopped_s + m["b"] + attempts_s + m["c"]
                   + label(m, short=True) + m["d"]),
        fw_orig,
    )
    if fw_new != fw_orig:
        fw_path.write_text(fw_new, encoding="utf-8")
        changed.append("frameworks/index.html")

    return changed


def collect_report(refresh_commits: bool = False, sync_ssh: bool = False) -> dict:
    """Gather all live and site metrics into a single dictionary."""
    # 1. Commit chart & commits
    chart_on_disk = json.loads((ROOT / "agent-infrastructure" / "commits-per-3-days.json").read_text(encoding="utf-8"))
    chart_doc, _ = rcc.load_or_refresh_data(WF_REPO, "origin/main", refresh_commits or WF_REPO.is_dir())
    commits_on_ref = int(chart_doc["commits_on_ref"])
    commits_floored = (commits_on_ref // 1000) * 1000

    # 2. Advisory fleet metrics
    adv = measure_advisory_fleet(sync_ssh=sync_ssh)

    # 3. Hard-gate metrics: every fleet machine through the last closed UTC day, harness rows out, from the workflow
    #    repo's producer. It fails closed, and a refusal is reported as one, never replaced by the page's figures.
    gate_live = measure_hard_gates(sync_ssh=sync_ssh)
    gate_site = read_site_hard_gates()

    # 4. Shipped resume reference figures & site scale comparison
    resume_ref, resume_problems = csf.resume_reference(ROOT / "resumes")
    scale_disagree, _ = csf.compare(ROOT, resume_ref)

    # 4b. script.js's literal fleet figures, against the agent page's stamp and the commit chart they follow
    try:
        sj_drift, sj_unchecked, sj_hits = sjf.check_text(
            (ROOT / "script.js").read_text(encoding="utf-8"), sjf.reference(ROOT))
        sj_error = ""
    except (OSError, ValueError) as e:
        sj_drift, sj_unchecked, sj_hits, sj_error = [], [], {}, str(e)

    # 5. Patents, Letters, Papers, Hero stats
    pat_truth = cpat.derive_patent_truth((ROOT / "patents" / "index.html").read_text(encoding="utf-8"))
    pat_n = pat_truth["n_apps"] if pat_truth else 0
    pat_f = pat_truth["n_families"] if pat_truth else 0
    pat_areas = pat_truth["areas"] if pat_truth else []
    let_stats = clc.derive_program_stats(str(ROOT))
    paper_n, paper_map = cpc.derive_n(str(ROOT))
    home_stats = json.loads((ROOT / "scripts" / "program_stats.json").read_text(encoding="utf-8")).get("home_stats", [])
    notes_doc = json.loads((ROOT / "scripts" / "notes_registry.json").read_text(encoding="utf-8"))

    metrics = [
        {
            "key": "commits_floored",
            "label": "Commits on origin/main (floored)",
            "live": f"{commits_floored:,}+ ({commits_on_ref:,} exact)",
            "site": f"{resume_ref.get('commits', 0):,}+",
            "ok": commits_floored == resume_ref.get("commits") and not any("commits" in d for d in scale_disagree),
        },
        {
            "key": "commit_chart_bins",
            "label": "Commit chart 3-day bins",
            "live": f"{chart_doc['bins']} bins through {chart_doc['captions']['through']} ({chart_doc['commits_in_series']:,} in series, peak {chart_doc['captions']['peak_value']:,})",
            "site": f"{chart_on_disk['bins']} bins through {chart_on_disk['captions']['through']} ({chart_on_disk['commits_in_series']:,} in series)",
            "ok": (
                chart_doc["bins"] == chart_on_disk.get("bins")
                and chart_doc["commits_in_series"] == chart_on_disk.get("commits_in_series")
                and rcc.main(["--check", "--quiet"]) == 0
            ),
        },
        {
            "key": "advisory_firings",
            "label": "Advisory warnings (every fleet machine)",
            "live": f"{adv['firings']:,} (floor {adv['firings_floor']:,}, {adv['classes']} classes, {adv['span_days']}d)",
            "site": f"floor {resume_ref.get('advisory', 0):,} ({resume_ref.get('advisory_classes', 0)} classes)",
            "ok": adv["firings_floor"] == resume_ref.get("advisory")
            and adv["classes"] == resume_ref.get("advisory_classes")
            and not any("advisory" in d or "warning" in d for d in scale_disagree),
        },
        {
            "key": "hard_gates",
            "label": "Hard-gate refusals (every fleet machine)",
            "live": hard_gate_live_text(gate_live),
            "site": f"{gate_site['stopped']:,} / {gate_site['attempts']:,} ({gate_site['overridden']} overridden, through {gate_site['date_iso']})",
            "unmeasured": gate_live.get("source") != "fleet_producer",
            "ok": (
                gate_live.get("source") == "fleet_producer"
                and gate_live["attempts"] == gate_site["attempts"]
                and gate_live["stopped"] == gate_site["stopped"]
                and gate_live["overridden"] == gate_site["overridden"]
                and gate_site["home_agree"]
                and gate_site["fw_agree"]
            ),
        },
        {
            "key": "script_js_figures",
            "label": "script.js fleet figures",
            "live": f"UNMEASURED: {sj_error}" if sj_error else f"{sum(sj_hits.values())} phrases follow the page's stamp",
            "site": "; ".join((sj_drift + ["UNCHECKED " + u for u in sj_unchecked])[:3]) or sj_error,
            "unmeasured": bool(sj_error),
            "ok": not sj_error and not sj_drift and not sj_unchecked,
        },
        {
            "key": "patents",
            "label": "USPTO patent portfolio",
            "live": f"{pat_n} applications across {pat_f} families ({len(pat_areas)} areas)",
            "site": f"{resume_ref.get('applications', 0)} applications across {resume_ref.get('families', 0)} families",
            "ok": pat_n == resume_ref.get("applications") and pat_f == resume_ref.get("families"),
        },
        {
            "key": "letters",
            "label": "Federal comment letters & recs",
            "live": f"{let_stats['n']} letters, {let_stats['dockets']} dockets, {let_stats['agencies']} agencies, {let_stats['recommendations']} recs",
            "site": f"{resume_ref.get('letters', 0)} letters",
            "ok": let_stats["n"] == resume_ref.get("letters"),
        },
        {
            "key": "papers_and_notes",
            "label": "Published SSRN papers & notes",
            "live": f"{paper_n} SSRN papers, {len(notes_doc.get('notes', []))} notes",
            "site": f"{resume_ref.get('ssrn', 0)} SSRN papers",
            "ok": paper_n == resume_ref.get("ssrn"),
        },
        {
            "key": "skills_and_state",
            "label": "Program skills & canonical state",
            "live": f"{resume_ref.get('skills', 0)} skills, {resume_ref.get('canonical_files', 0)} state files, overlap {resume_ref.get('overlap', 0)} (peak {resume_ref.get('peak', 0)})",
            "site": f"{resume_ref.get('skills', 0)} skills, {resume_ref.get('canonical_files', 0)} state files",
            "ok": not scale_disagree and not resume_problems,
        },
    ]

    return {
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "all_ok": all(m["ok"] for m in metrics) and not scale_disagree and not resume_problems,
        "metrics": metrics,
        "raw": {
            "commits_on_ref": commits_on_ref,
            "commits_floored": commits_floored,
            "advisory": adv,
            "hard_gates_live": gate_live,
            "hard_gates_site": gate_site,
            "patents": {"applications": pat_n, "families": pat_f, "areas": len(pat_areas)},
            "letters": {
                "federal_letters": let_stats["n"],
                "dockets": let_stats["dockets"],
                "agencies": let_stats["agencies"],
                "recommendations": let_stats["recommendations"],
            },
            "papers": {"count": paper_n, "slugs": sorted(paper_map) if isinstance(paper_map, list) else sorted(paper_map.keys())},
            "notes": {"count": len(notes_doc.get("notes", []))},
            "home_stats": {s["key"]: s["value"] for s in home_stats},
            "scale_disagreements": scale_disagree,
            "resume_problems": resume_problems,
        },
    }


def print_report(rep: dict):
    print("=== Tokenization Systems: Site Metrics & Sync Report ===")
    print(f"Generated: {rep['generated_at']}\n")
    print(f"{'Metric':34s} | {'Live / Authoritative':46s} | {'Status':6s}")
    print("-" * 92)
    for m in rep["metrics"]:
        status = "OK" if m["ok"] else ("UNMEASURED" if m.get("unmeasured") else "DRIFT")
        print(f"{m['label']:34s} | {m['live']:46s} | {status:6s}")
        if not m["ok"]:
            print(f"  -> Site currently shows: {m['site']}")
    if rep["raw"]["scale_disagreements"]:
        print("\nScale disagreements:")
        for d in rep["raw"]["scale_disagreements"]:
            print(f"  - {d}")
    print("\nOverall status:", "ALL METRICS IN SYNC" if rep["all_ok"] else "DRIFT DETECTED (run with --write to update)")


def run_write_pipeline(sync_ssh: bool = False, with_resumes: bool = False) -> int:
    print("1. Measuring fleet metrics and hard-gate outcomes...")
    rep = collect_report(refresh_commits=True, sync_ssh=sync_ssh)

    # Optionally refresh shipped DOCX/PDF resumes if --with-resumes is requested or if floors moved
    if with_resumes and WF_REPO.is_dir():
        venv_py = Path(os.path.expanduser("~/.local/state/cryptozach/venvs/docx/bin/python"))
        py_bin = str(venv_py) if venv_py.is_file() else sys.executable
        producer = WF_REPO / "resumes" / "_render" / "refresh_shipped_measured_figures.py"
        if producer.is_file():
            print("2. Refreshing shipped resume DOCX/PDF files...")
            subprocess.run(
                [py_bin, str(producer), "--ship-dir", str(ROOT / "resumes"), "--in-place"],
                cwd=str(WF_REPO), check=True,
            )

    print("3. Updating hard-gate refusal counts across index.html, agent-infrastructure/index.html, and frameworks/index.html...")
    gate = rep["raw"]["hard_gates_live"]
    gate_refused = gate.get("source") != "fleet_producer"
    if gate_refused:
        print(f"   Hard-gate surfaces left unchanged: {hard_gate_live_text(gate)}")
        gate_changed = None
    else:
        gate_changed = apply_hard_gate_updates(gate)
        # The per-class table and its explorer, from the same measurement (2026-12-22).
        try:
            gate_changed = gate_changed + rft.write_gates(ROOT, gate, machines_label(gate.get("machines")) or "",
                                                          machines_label(gate.get("machines"), short=True) or "")
        except (OSError, ValueError) as e:
            print(f"Generator failed: render_fleet_tables.write_gates: {e}", file=sys.stderr)
            return 1
    if gate_changed:
        print("   Updated hard-gate surfaces:", ", ".join(gate_changed))
    elif gate_changed is not None:
        print("   Hard-gate surfaces already up to date.")

    print("4. Refreshing interactive commit chart and scale figures...")
    rcc.main(["--write", "--refresh"])

    print("5. Running site generators (home stats, letters, letter counts, patents, notes, chrome, sitemap)...")
    generators = [
        [sys.executable, "scripts/render_fleet_tables.py", "--write-counts"],
        [sys.executable, "scripts/measure_onchain_months.py", "--write"],
        [sys.executable, "scripts/render_home_stats.py", "--write"],
        [sys.executable, "scripts/render_letters.py", "--write"],
        [sys.executable, "scripts/render_letter_count.py", "--write"],
        [sys.executable, "scripts/check_patent_count.py", "--write"],
        [sys.executable, "scripts/render_notes.py", "--write"],
        [sys.executable, "scripts/render_brand.py", "--write"],
        [sys.executable, "scripts/render_chrome.py", "--write"],
        [sys.executable, "scripts/update_sitemap_lastmod.py"],
    ]
    unmeasured = []
    for cmd in generators:
        r = subprocess.run(cmd, cwd=str(ROOT))
        # These two measure before they write. Exit 2 is "could not be measured, nothing written": the rest goes on.
        if r.returncode == 2 and cmd[1] in ("scripts/render_fleet_tables.py", "scripts/measure_onchain_months.py"):
            unmeasured.append(cmd[1])
            continue
        if r.returncode != 0:
            print(f"Generator failed: {' '.join(cmd)}", file=sys.stderr)
            return r.returncode

    print("5b. Rewriting script.js's fleet figures from the agent page's stamp and the commit chart...")
    rc = sjf.main(["--write", "--quiet", "--root", str(ROOT)])
    if rc != 0:
        print("Generator failed: scripts/sync_script_js_figures.py --write", file=sys.stderr)
        return rc

    print("6. Running verification guard suite...")
    guards = [
        [sys.executable, "scripts/check_scale_figures.py"],
        [sys.executable, "scripts/check_agent_infra_stats.py"],
        [sys.executable, "scripts/render_fleet_tables.py", "--check"],
        [sys.executable, "scripts/sync_script_js_figures.py", "--check"],
        [sys.executable, "scripts/render_commit_chart.py", "--check"],
        [sys.executable, "scripts/render_home_stats.py", "--check"],
        [sys.executable, "scripts/check_home_stats.py"],
        [sys.executable, "scripts/render_letters.py", "--check"],
        [sys.executable, "scripts/render_letter_count.py", "--check"],
        [sys.executable, "scripts/check_letter_count.py"],
        [sys.executable, "scripts/check_patent_count.py", "--check"],
        [sys.executable, "scripts/check_paper_count.py"],
        [sys.executable, "scripts/render_notes.py", "--check"],
        [sys.executable, "scripts/render_brand.py", "--check"],
        [sys.executable, "scripts/render_chrome.py", "--check"],
    ]
    for cmd in guards:
        r = subprocess.run(cmd, cwd=str(ROOT))
        if r.returncode != 0:
            print(f"Guard failed: {' '.join(cmd)}", file=sys.stderr)
            return r.returncode

    if unmeasured:
        print("\nupdate_site_metrics: UNMEASURED and left as they were: the figures of " + ", ".join(unmeasured))
    if gate_refused:
        print("\nupdate_site_metrics: other surfaces updated and verified; the HARD-GATE figures are UNMEASURED and were "
              "left as they were (the producer refused). Exit 3.")
        return 3
    if unmeasured:
        return 3
    print("\nupdate_site_metrics: ALL SITE METRICS UPDATED AND VERIFIED.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--json", action="store_true", help="Print JSON metrics report")
    ap.add_argument("--check", action="store_true", help="Exit 1 if any metric has drifted")
    ap.add_argument("--write", action="store_true", help="Update all drifted site surfaces and run guards")
    ap.add_argument("--sync-fleet", action="store_true", help="Sync peer fleet host over SSH before measuring")
    ap.add_argument("--with-resumes", action="store_true", help="Also refresh shipped DOCX/PDF resumes when --write is set")
    args = ap.parse_args(argv)

    if args.write:
        return run_write_pipeline(sync_ssh=args.sync_fleet, with_resumes=args.with_resumes)

    rep = collect_report(refresh_commits=False, sync_ssh=args.sync_fleet)
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        print_report(rep)

    if args.check and not rep["all_ok"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
