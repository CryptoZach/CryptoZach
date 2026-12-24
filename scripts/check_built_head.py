#!/usr/bin/env python3
"""check_built_head.py: every built page keeps its share tags inside an explicit <head>.

RUN IT ON THE BUILT OUTPUT, after build:minify-html. The source pages all have a <head>.

WHY. HTML lets a page leave the <head> tag out, and a browser puts it back. LinkedIn's reader does not. Until
December 23, 2026 the build ran html-minifier-terser with --remove-optional-tags, which strips <head>, </head> and
<body>. LinkedIn then read none of the og: tags: its Post Inspector said "No image found" and took the page's <h1> for
the title, for the agent-infrastructure page and the homepage alike. The same page served from its source, with the
same tags and its <head>, came up with its title and its image.

PASS: each page with an og: tag has <head> before the first of them and </head> after the last. Exit 1 names the pages
that do not. Exit 2 when no page with an og: tag was found, because then this check has looked at nothing.

Usage:   python3 scripts/check_built_head.py _site
         python3 scripts/check_built_head.py --selftest
"""
import re
import sys
import tempfile
from pathlib import Path

OPEN, CLOSE = re.compile(r"<head(?=[\s>])", re.I), re.compile(r"</head\s*>", re.I)
SHARE = re.compile(r"<meta\b[^>]*\bproperty\s*=\s*[\"']?og:", re.I)


def fault(html):
    """None for a page without share tags or with all of them inside <head>, else what is wrong."""
    at = [m.start() for m in SHARE.finditer(html)]
    if not at:
        return None
    first, last = OPEN.search(html), None
    for last in CLOSE.finditer(html):
        break
    if first is None or first.start() > at[0]:
        return "no <head> tag before its og: tags"
    if last is None or last.start() < at[-1]:
        return "no </head> tag after its og: tags"
    return None


def check(root):
    seen, bad = 0, []
    for page in sorted(Path(root).rglob("*.html")):
        html = page.read_text(encoding="utf-8", errors="replace")
        if not SHARE.search(html):
            continue
        seen += 1
        why = fault(html)
        if why:
            bad.append("%s: %s" % (page.relative_to(root), why))
    if not seen:
        print("check_built_head: no page with an og: tag under %s, so nothing was checked" % root, file=sys.stderr)
        return 2
    for line in bad[:20]:
        print("check_built_head: " + line, file=sys.stderr)
    print("check_built_head: %d page(s) with og: tags, %d without an explicit <head> around them" % (seen, len(bad)))
    return 1 if bad else 0


def selftest():
    og = '<meta property="og:title" content="T"><meta property="og:image" content="https://e.org/a.png">'
    good = '<!doctype html><html lang="en"><head><meta charset="utf-8">%s</head><body><header><h1>T</h1></header></body></html>' % og
    cases = ((good, 0), (good.replace("<head>", ""), 1), (good.replace("<head>", "").replace("</head>", ""), 1), (good.replace("</head>", ""), 1),
             ('<!doctype html><html lang="en"><meta charset="utf-8">%s<header>x</header>' % og, 1), ("<!doctype html><p>no share tags", 2))
    for html, want in cases:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "index.html").write_text(html, encoding="utf-8")
            got = check(d)
        if got != want:
            print("check_built_head --selftest: wanted %d, got %d for %s" % (want, got, html[:90]), file=sys.stderr)
            return 1
    print("check_built_head --selftest: %d of %d" % (len(cases), len(cases)))
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        sys.exit(selftest())
    if len(sys.argv) != 2:
        sys.exit("usage: check_built_head.py _site | --selftest")
    sys.exit(check(sys.argv[1]))
