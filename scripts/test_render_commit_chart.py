#!/usr/bin/env python3
"""test_render_commit_chart.py: a window in which the machines stood still is in the data and not in the drawing, in Python and in script.js alike."""
import datetime as dt
import json
import re
import subprocess
import unittest

import render_commit_chart as rcc


def day(y, m, d):
    return (dt.date(y, m, d) - rcc.START).days


class Stops(unittest.TestCase):
    def test_windows_of_the_two_stops(self):
        n = day(2026, 12, 29) + 1
        self.assertEqual(rcc.offline_windows(n, 1), [day(2026, 10, 4), day(2026, 12, 26), day(2026, 12, 27), day(2026, 12, 28)])
        self.assertEqual(rcc.offline_windows(n // 3, 3), [day(2026, 10, 4) // 3, day(2026, 12, 27) // 3])

    def test_a_short_stop_leaves_its_window_in(self):
        old, rcc.OFFLINE = rcc.OFFLINE, [(dt.datetime(2026, 11, 24, 8, 0), dt.datetime(2026, 11, 24, 13, 0), "a short one")]
        try:
            self.assertEqual(rcc.offline_windows(303, 1), [])
        finally:
            rcc.OFFLINE = old

    def test_an_unknown_stop_is_named_and_a_listed_or_early_one_is_not(self):
        ts = lambda *a: int(dt.datetime(*a, tzinfo=rcc.ZONE).timestamp())  # noqa: E731
        self.assertEqual(rcc.unlisted_stops([ts(2026, 10, 3, 21, 11), ts(2026, 10, 4, 23, 31)]), [])
        self.assertEqual(rcc.unlisted_stops([ts(2026, 4, 1, 0, 0), ts(2026, 4, 3, 0, 0)]), [])
        self.assertEqual(rcc.unlisted_stops([ts(2026, 11, 3, 0, 0), ts(2026, 11, 3, 23, 0)]), [])
        self.assertEqual(rcc.unlisted_stops([ts(2026, 11, 3, 0, 0), ts(2026, 11, 4, 0, 0)]), [(dt.datetime(2026, 11, 3), dt.datetime(2026, 11, 4))])

    def test_the_line_ends_before_a_last_stop_and_crosses_an_earlier_one_as_dashes(self):
        doc = json.loads(rcc.JSON_PATH.read_text(encoding="utf-8"))
        svg = rcc.build_svg(doc["series"])
        gaps = re.findall(r'<path d="([^"]*)"[^>]*stroke-dasharray', svg)
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0].count("M"), 1, "one stop lies inside the drawing, the other at its end")
        drawn = rcc.drawn_windows(len(doc["series"]))
        self.assertEqual(rcc.captions(doc["series"])["drawn_through"], "26 December 2026")
        self.assertEqual(rcc.captions(doc["series"])["through"], "29 December 2026")
        self.assertEqual(doc["series"][drawn[-1]], rcc.captions(doc["series"])["peak_value"])
        self.assertEqual(sum(doc["series"]), doc["commits_in_series"], "the data keep every commit")


class SameInTheBrowser(unittest.TestCase):
    """script.js draws the chart again when the page loads. Its line must be the one of the picture."""

    def test_script_js_builds_the_same_paths(self):
        js = (rcc.ROOT / "script.js").read_text(encoding="utf-8")
        start = js.index("  function initCommitChart(){")
        body = js[start:js.index("  if(document.readyState === 'loading'){", start)]
        doc = rcc.JSON_PATH.read_text(encoding="utf-8")
        run = r"""
        const made = {};
        const el = (id, tag) => made[id] = made[id] || {id, tagName: tag || 'g', a: {}, setAttribute(k, v){ this.a[k] = v; }, getAttribute(k){ return this.a[k]; },
          addEventListener(t, f){ (this.on = this.on || {})[t] = f; }, querySelectorAll(){ return []; }, getBoundingClientRect(){ return {left: 0, width: 960}; }, set innerHTML(v){ this.html = v; }, get innerHTML(){ return this.html || ''; }};
        const DOC = %s;
        global.document = {getElementById(id){ if(id === 'ai-commit-chart-data') return {textContent: JSON.stringify(DOC)};
          return el(id, /line$|gap$/.test(id) && !/cursor/.test(id) ? 'path' : 'g'); }, querySelector(){ return null; }, querySelectorAll(){ return []; }};
        global.fetch = undefined;
        %s
        initCommitChart();
        const out = {};
        const press = (k, v) => made['ai-commit-chart'].on.click({target: {closest: s => s === 'button[data-cc-' + k + ']' ? {getAttribute: () => v, classList: {toggle(){}}, setAttribute(){}} : null}});
        const take = name => out[name] = {line: made['ai-cc-line'].a.d, gap: made['ai-cc-gap'].a.d, readout: made['ai-cc-readout'].html};
        take('3d'); press('mode', '1d'); take('1d'); press('mode', 'cum'); take('cum'); press('mode', '3d'); press('range', '30'); take('30');
        console.log(JSON.stringify(out));
        """ % (doc, body)
        got = json.loads(subprocess.run(["node", "-e", run], capture_output=True, text=True, check=True).stdout)
        svg = rcc.build_svg(json.loads(doc)["series"])
        line, gap = re.search(r'<path d="([^"]*)"[^>]*stroke-width="2.2"', svg).group(1), re.search(r'<path d="([^"]*)"[^>]*stroke-dasharray', svg).group(1)
        self.assertEqual(got["3d"]["line"], line)
        self.assertEqual(got["3d"]["gap"], gap)
        ys = lambda d: [float(y) for y in re.findall(r"[ML][\d.]+,([\d.]+)", d)]  # noqa: E731
        self.assertEqual(got["1d"]["gap"].count("M"), 2, "both stops lie inside the daily view")
        self.assertLess(max(ys(got["1d"]["line"])[-60:]), 330, "no drop to zero in the last weeks of the daily view")
        self.assertEqual(got["cum"]["gap"], "", "the cumulative line has no gap")
        self.assertEqual(got["cum"]["line"].count("L"), len(json.loads(doc)["series"]))
        self.assertEqual(got["30"]["gap"], "")
        self.assertIn("Peak and latest <strong>9,202</strong> (24-26 Dec)", got["3d"]["readout"])
        self.assertIn("Latest <strong>2,909</strong> (29 Dec)", got["1d"]["readout"])


if __name__ == "__main__":
    unittest.main()
