#!/usr/bin/env python3
"""test_update_site_metrics_hard_gates.py: the hard-gate figures come from the fleet producer or not at all.

WHY THIS EXISTS. scripts/update_site_metrics.py once counted the fleet's hard-gate log rows itself. That raw count
published 312 refusals and 16 overrides that a test harness wrote (the page carried 20,448 of 20,510 with 62 overrides
through 2026-11-19, where the figure net of harness rows is 20,136 of 20,182 with 46). With only one host's table it
fell back to reading the page's own figures, so --check compared the page with itself and reported no drift. It now
reads `advisory_effectiveness_fleet.py refusals --through <last closed UTC day> --json` from the workflow repo, and
when that producer refuses, the measurement is a refusal too.

These arms run the tool against a FAKE workflow repo whose producer prints what each arm needs, so they run in CI with
no fleet. The measurement arms fail on the pre-fix tool (there was no refusal source, the raw counter read the host's
own log, and a missing peer came back as site_fallback). The write-half arms test behaviour the old tool already had,
and pass on it by design. The fake producer's day is one no served page carries, so no arm can pass by reading the
page back.

The ratio arms (2026-11-22): the pages say the gates "held in about X of every Y attempts". Nothing wrote or read that
sentence, so 52 overrides at the 2026-11-21 attempts would have made "399 of every 400" false with every check
passing. update_site_metrics.py now writes it as a floor (override_ratio) and check_agent_infra_stats.py refuses one
the figures do not bear out. Point those arms at another copy of the checker with CAIS_UNDER_TEST=<path>.

The machine-label arms (2026-12-17): the sentences said "both of the fleet's machines" as a literal while the producer
summed a third host's table from 2026-12-11. The label is now written from the hosts whose log had begun by the cutoff
day, and every sentence takes it with its figure, in either direction.

Run: python3 scripts/test_update_site_metrics_hard_gates.py    (exit 0 when every arm passes)
Point it at another copy of the tool with USM_UNDER_TEST=<path>.
"""
import datetime as dt
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TOOL = Path(os.environ.get("USM_UNDER_TEST", str(HERE / "update_site_metrics.py")))

GOOD = {
    "v": 1, "through": "2030-01-31", "refused": 90, "overridden": 10, "attempts": 100, "override_rate": 0.1,
    "raw": {"refused": 95, "overridden": 12}, "harness": {"refused": 5, "overridden": 2},
    "ambiguous": {"refused": 3, "overridden": 1},
    "classes": [{"class": "a", "refused": 60, "overridden": 5}, {"class": "b", "refused": 20, "overridden": 4},
                {"class": "c", "refused": 10, "overridden": 1}],
    "hosts": [{"host": "Zachs-MacBook-Pro"}, {"host": "pop-os"}],
}

PRODUCER = r'''#!/usr/bin/env python3
import json, os, sys
open(os.environ["FAKE_ARGV_LOG"], "a").write(json.dumps(sys.argv[1:]) + "\n")
mode = os.environ["FAKE_MODE"]
if mode == "refuse":
    sys.stderr.write("refusals: pop-os table is 61.2 h old (bound 48 h)\n"); sys.exit(3)
if mode == "garbage":
    print("not json"); sys.exit(0)
doc = json.loads(os.environ["FAKE_DOC"])
print(json.dumps(doc))
'''


def load_tool(wf_repo: Path):
    os.environ["CZ_WORKFLOW_REPO"] = str(wf_repo)
    spec = importlib.util.spec_from_file_location("usm_under_test_%d" % len(sys.modules), str(TOOL))
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ROOT / "scripts"))
    spec.loader.exec_module(mod)
    return mod


def fake_repo(tmp: Path) -> Path:
    wf = tmp / "wf"
    (wf / "scripts").mkdir(parents=True)
    (wf / "scripts" / "advisory_effectiveness_fleet.py").write_text(PRODUCER, encoding="utf-8")
    return wf


def measure(mod, mode, doc=None, through="2030-01-31"):
    os.environ["FAKE_MODE"] = mode
    os.environ["FAKE_DOC"] = json.dumps(doc if doc is not None else GOOD)
    try:
        return mod.measure_hard_gates(through=through)
    except TypeError:
        # The pre-fix signature took cutoff_date positionally. Call it that way, so a control run grades what the old
        # measurement RETURNS (site_fallback, the page's own figures) rather than failing on the signature alone.
        return mod.measure_hard_gates(through)


def main() -> int:
    failures = []

    def check(name, ok, detail=""):
        print("%s  %s%s" % ("PASS" if ok else "FAIL", name, ("  (" + detail + ")") if detail and not ok else ""))
        if not ok:
            failures.append(name)

    tmp = Path(tempfile.mkdtemp(prefix="usm_hard_gates_"))
    try:
        wf = fake_repo(tmp)
        argv_log = tmp / "argv.jsonl"
        os.environ["FAKE_ARGV_LOG"] = str(argv_log)
        # An empty HOME, so a pre-fix tool's raw counter finds no host log of its own to count.
        os.environ["HOME"] = str(tmp / "home")
        (tmp / "home").mkdir()
        mod = load_tool(wf)

        g = measure(mod, "good")
        check("a producer figure is read as the measurement", g.get("source") == "fleet_producer", str(g.get("source")))
        check("refused, overridden and attempts map through",
              (g.get("stopped"), g.get("overridden"), g.get("attempts")) == (90, 10, 100), str(g)[:200])
        check("the class count is the producer's", g.get("armed_classes") == 3, str(g.get("armed_classes")))
        check("the cutoff is the producer's through day", g.get("cutoff_date") == "2030-01-31", str(g.get("cutoff_date")))
        check("the harness rows ride beside the figure", g.get("harness") == {"refused": 5, "overridden": 2})
        calls = [json.loads(x) for x in argv_log.read_text().splitlines()] if argv_log.exists() else []
        check("the producer is asked for refusals through the day, as JSON",
              bool(calls) and calls[-1] == ["refusals", "--through", "2030-01-31", "--json"], str(calls[-1:]))

        r = measure(mod, "refuse")
        check("a producer refusal is a refusal, not the page's figures", r.get("source") == "refused", str(r.get("source")))
        check("the refusal carries the producer's reason", "61.2 h old" in str(r.get("reason", "")), str(r.get("reason")))
        check("no refusal reads as site_fallback", r.get("source") != "site_fallback")
        live = getattr(mod, "hard_gate_live_text", lambda x: "")(r)
        check("the report shows a refusal as UNMEASURED", live.startswith("UNMEASURED"), live[:80])

        bad = dict(GOOD, attempts=101)
        check("attempts that are not refused plus overridden are refused",
              measure(mod, "good", doc=bad).get("source") == "refused")
        check("unreadable producer output is refused", measure(mod, "garbage").get("source") == "refused")

        if hasattr(mod, "last_closed_utc_day"):
            now = dt.datetime(2026, 11, 22, 0, 30, tzinfo=dt.timezone.utc)
            check("the last closed UTC day is yesterday", mod.last_closed_utc_day(now) == "2026-11-21")
        else:
            check("the last closed UTC day is yesterday", False, "no last_closed_utc_day")

        # The write half: on copies of the three served pages, every surface takes the same figure.
        site = tmp / "site"
        for rel in ("index.html", "agent-infrastructure/index.html", "frameworks/index.html"):
            (site / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / rel, site / rel)
        mod.ROOT = site
        # Figures no served page carries, so the write must change every page whatever the pages hold today.
        gate = dict(g, attempts=31415, stopped=31400, overridden=15, armed_classes=17, bar_pct=99.95,
                    cutoff_date="2031-04-15")
        changed = mod.apply_hard_gate_updates(gate)
        back = mod.read_site_hard_gates()
        check("every hard-gate surface takes the figure",
              (back["attempts"], back["stopped"], back["overridden"]) == (31415, 31400, 15), str(back))
        check("the homepage and frameworks sentences agree with the page", back["home_agree"] and back["fw_agree"],
              str(back))
        ai = (site / "agent-infrastructure/index.html").read_text(encoding="utf-8")
        check("the attempts row names the producer's class count", "Actions of 17 kinds that reached a hard gate" in ai)
        check("the note dates the hard gates by the producer's day", "measurement date: hard gates 2031-04-15, " in ai)
        check("the three pages were written", sorted(changed) == sorted(
            ["index.html", "agent-infrastructure/index.html", "frameworks/index.html"]), str(changed))

        # The override ratio follows the figure, as a floor, and a sentence the figures do not bear out blocks.
        home = (site / "index.html").read_text(encoding="utf-8")
        check("the homepage ratio follows the figure (15 in 31,415 is one in 2,094: 999 of every 1000)",
              "holding in about 999 of every 1000 attempts" in home)
        check("the agent page ratio follows the figure", "held in about 999 of every 1000 measured attempts" in ai)
        ratio = getattr(mod, "override_ratio", None)
        check("the ratio is a floor at each boundary", ratio is not None and (
            ratio(20776, 47), ratio(20781, 52), ratio(100, 0), ratio(1000, 100), ratio(100, 11)) == (
            (399, 400), (299, 300), (999, 1000), (9, 10), None))
        cais = os.environ.get("CAIS_UNDER_TEST", str(HERE / "check_agent_infra_stats.py"))

        def run_cais():
            r = subprocess.run([sys.executable, cais, "--root", str(site)], capture_output=True, text=True,
                               timeout=120)
            return r.returncode, r.stdout + r.stderr

        rc, out = run_cais()
        check("check_agent_infra_stats passes the written pages", rc == 0, out[-200:])
        # The headline strip follows the same ratio, and a strip that differs from the body blocks (2026-11-29).
        check("the agent page's headline strip follows the ratio", "<strong>999 in 1000</strong>" in ai)
        ai_path0 = site / "agent-infrastructure" / "index.html"
        ai_path0.write_text(ai.replace("<strong>999 in 1000</strong>", "<strong>299 in 300</strong>"), encoding="utf-8")
        rc, out = run_cais()
        check("a headline ratio that differs from the body blocks (exit 1) and is named",
              rc == 1 and "HEADLINE RATIO" in out, out[-300:])
        ai_path0.write_text(ai, encoding="utf-8")
        # 52 overrides at 20,781 attempts is one in 399.6, so "399 of every 400" would overstate the hold.
        mod.apply_hard_gate_updates(dict(gate, attempts=20781, stopped=20729, overridden=52))
        ai_path = site / "agent-infrastructure" / "index.html"
        ai = ai_path.read_text(encoding="utf-8")
        check("52 overrides in 20,781 attempts writes 299 of every 300",
              "held in about 299 of every 300 measured attempts" in ai)
        # The same floor in other words, "X times in Y", on the frameworks page (2026-12-22).
        fw_path = site / "frameworks" / "index.html"
        fw = fw_path.read_text(encoding="utf-8")
        check("the frameworks sentence states the ratio as 299 times in 300",
              "refused the prohibited action 299 times in 300 (20,729 of 20,781" in fw)
        fw_path.write_text(fw.replace("299 times in 300", "399 times in 400"), encoding="utf-8")
        rc, out = run_cais()
        check("a stale 'times in' ratio blocks and is named (frameworks)",
              rc == 1 and "OVERRIDE RATIO: frameworks/index.html" in out, out[-300:])
        fw_path.write_text(fw, encoding="utf-8")
        ai_path.write_text(ai.replace("The other 52 went ahead as exceptions", "The other 51 went ahead as exceptions"), encoding="utf-8")
        rc, out = run_cais()
        check("a callout with another count of exceptions blocks and is named",
              rc == 1 and "callout exceptions sentence says 51" in out, out[-300:])
        ai_path.write_text(ai, encoding="utf-8")
        ai_path.write_text(ai.replace("about 299 of every 300", "about 399 of every 400"), encoding="utf-8")
        rc, out = run_cais()
        check("a ratio the figures do not bear out blocks (exit 1) and is named", rc == 1 and "OVERRIDE RATIO" in out,
              out[-300:])

        # The machine label follows the hosts the figure covers (2026-12-17).
        check("hosts with no first_ts count as measured machines", g.get("machines") == 2, str(g.get("machines")))
        three = dict(GOOD, through="2026-12-16", hosts=[
            {"host": "a", "first_ts": "2026-07-10T04:24:24Z"}, {"host": "b", "first_ts": "2026-08-30T08:46:56Z"},
            {"host": "c", "first_ts": "2026-12-11T10:13:50Z"}])
        g3 = measure(mod, "good", doc=three, through="2026-12-16")
        check("three hosts whose logs began by the cutoff are three machines", g3.get("machines") == 3,
              str(g3.get("machines")))
        g2 = measure(mod, "good", doc=dict(three, through="2026-11-21"), through="2026-11-21")
        check("a host whose log began after the cutoff is not counted", g2.get("machines") == 2, str(g2.get("machines")))
        mod.apply_hard_gate_updates(dict(gate, machines=3))
        home3 = (site / "index.html").read_text(encoding="utf-8")
        ai3 = (site / "agent-infrastructure/index.html").read_text(encoding="utf-8")
        fw3 = (site / "frameworks/index.html").read_text(encoding="utf-8")
        check("the homepage sentence names all three machines", "gates on all three of the fleet's machines, through" in home3)
        check("the attempts row names all three machines",
              "kinds that reached a hard gate, on all three of the fleet's machines, through 2031-04-15" in ai3)
        check("the callout names all three machines",
              "actions stopped at a hard gate, on all three of the fleet's machines through 15 April 2031" in ai3)
        check("the caption names all three machines", "row was measured 2031-04-15 over all three machines" in ai3)
        check("the frameworks sentence names all three machines", "attempts across all three machines)" in fw3)
        check("no hard-gate sentence still names both machines", not any(
            s in t for s, t in (("gates on both of the fleet's machines", home3),
                                ("hard gate, on both of the fleet", ai3), ("attempts across both machines", ai3 + fw3),
                                ("over both machines", ai3))))
        rc, out = run_cais()
        check("check_agent_infra_stats passes the relabeled pages", rc == 0, out[-200:])
        back3 = mod.read_site_hard_gates()
        check("the relabeled pages read back with their figures", (back3["attempts"], back3["stopped"]) == (31415, 31400)
              and back3["home_agree"] and back3["fw_agree"], str(back3))
        mod.apply_hard_gate_updates(dict(gate, machines=2))
        home2 = (site / "index.html").read_text(encoding="utf-8")
        ai2 = (site / "agent-infrastructure/index.html").read_text(encoding="utf-8")
        check("two machines relabel every sentence back to both",
              "gates on both of the fleet's machines, through" in home2 and "at a hard gate, on both of the fleet's machines through" in ai2
              and "reached a hard gate, on both of the fleet's machines, through" in ai2 and "over both machines" in ai2 and "of these gates on all three" not in home2)
        mod.apply_hard_gate_updates(dict(gate, machines=None))
        check("an unmeasured machine count leaves each label as it is",
              "gates on both of the fleet's machines, through" in (site / "index.html").read_text(encoding="utf-8"))
        label = getattr(mod, "machines_label", None)
        check("the label reads in words to ten and digits past it", label is not None and (
            label(2), label(3, short=True), label(12), label(1), label(None)) == (
            "both of the fleet's machines", "all three machines", "all 12 of the fleet's machines", None, None))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("%d failed" % len(failures) if failures else "all arms passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
