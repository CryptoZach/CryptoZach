#!/usr/bin/env python3
"""keep_site_scores.py: keep the scores of each test of the live site, and let its bulky reports go.

WHY. lighthouse.yml tests five pages after each deploy. One set of reports has about 20 MB, and 48 of them lay stored at
GitHub on January 1, 2027. What is worth keeping is a line of numbers per page. This program writes that line into one
table, scores.tsv, at refs/notes/site-scores, which is no branch and no tag. Reports older than three days are then read
for their own lines and deleted. A set that cannot be read stays, and the run names it.

  git fetch origin +refs/notes/site-scores:refs/notes/site-scores && git show refs/notes/site-scores:scores.tsv

USE
  python3 scripts/keep_site_scores.py              in lighthouse.yml, with GITHUB_TOKEN and GITHUB_REPOSITORY
  python3 scripts/keep_site_scores.py --selftest   its own arms, without the network
Exit: 0 done, 1 not done. The test of the site stands either way.
"""
import datetime
import glob
import io
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import write_build_note as wbn

REF = "refs/notes/site-scores"
FILE = "scores.tsv"
SET = "lighthouse-results"
FOLDER = ".lighthouseci"
KEEP_DAYS = 3
HEAD = "time\tpage\tperformance\taccessibility\tbest practices\tseo\tlargest paint, ms\tblocked, ms\tshift\tbytes"
SCORES = ("performance", "accessibility", "best-practices", "seo")
NUMBERS = (("largest-contentful-paint", "%.0f"), ("total-blocking-time", "%.0f"), ("cumulative-layout-shift", "%.3f"), ("total-byte-weight", "%.0f"))


def line(report):
    """One report as a line of the table. ValueError for a text that is no report."""
    try:
        d = json.loads(report)
        when, page, cats, audits = d["fetchTime"], d["requestedUrl"], d["categories"], d["audits"]
    except (ValueError, KeyError, TypeError) as x:
        raise ValueError("no report: %s" % type(x).__name__)

    def part(table, key, field, form):
        v = (table.get(key) or {}).get(field)
        return form % v if isinstance(v, (int, float)) else ""
    return "\t".join([str(when), str(page)] + [part(cats, k, "score", "%.2f") for k in SCORES]
                     + [part(audits, k, "numericValue", form) for k, form in NUMBERS])


def joined(old, new):
    rows = [r for r in (old or "").splitlines() if r and r != HEAD] + list(new)
    return "\n".join([HEAD] + sorted(set(rows))) + "\n"


def lines_of_set(body):
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        names = [n for n in z.namelist() if os.path.basename(n).startswith("lhr-") and n.endswith(".json")]
        out = [line(z.read(n).decode("utf-8")) for n in names]
    if not out:
        raise ValueError("the set holds no report")
    return out


def old_sets(ask, repo, now):
    rows = json.loads(ask("/repos/%s/actions/artifacts?per_page=100&name=%s" % (repo, SET)))["artifacts"]
    limit = (now - datetime.timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [a for a in rows if a.get("name") == SET and not a.get("expired") and (a.get("created_at") or "9") < limit]


def keep(ask, repo, now, folder=FOLDER, cwd=None):
    """Write the lines first, delete second. Returns (lines read, sets deleted, sets left because they were unreadable)."""
    new, read, left = [], [], []
    for path in glob.glob(os.path.join(folder, "lhr-*.json")):
        with open(path, encoding="utf-8") as fh:
            new.append(line(fh.read()))
    for a in old_sets(ask, repo, now):
        try:
            new += lines_of_set(ask("/repos/%s/actions/artifacts/%s/zip" % (repo, a["id"])))
            read.append(a["id"])
        except (ValueError, zipfile.BadZipFile, urllib.error.URLError, OSError) as x:
            left.append("%s (%s)" % (a.get("id"), type(x).__name__))
    if new:
        wbn.put_note(REF, FILE, lambda old: joined(old, new), "the scores of the live site", cwd=cwd)
    for i in read:
        ask("/repos/%s/actions/artifacts/%s" % (repo, i), method="DELETE")
    return len(new), len(read), left


def main():
    if not os.environ.get("GITHUB_TOKEN") or not os.environ.get("GITHUB_REPOSITORY"):
        print("::warning::no scores kept: GITHUB_TOKEN or GITHUB_REPOSITORY is not set")
        return 1
    try:
        ask = wbn.asker(os.environ["GITHUB_TOKEN"], os.environ.get("GITHUB_API_URL") or "https://api.github.com")
        lines, gone, left = keep(ask, os.environ["GITHUB_REPOSITORY"], datetime.datetime.now(datetime.timezone.utc))
    except (RuntimeError, ValueError, KeyError, urllib.error.URLError, OSError, subprocess.SubprocessError) as x:
        print("::warning::no scores kept: %s: %s" % (type(x).__name__, str(x)[:300]))
        return 1
    print("%d lines kept in %s, %d old sets of reports deleted" % (lines, REF, gone))
    if left:
        print("::warning::%d sets were unreadable and stay: %s" % (len(left), ", ".join(left)[:400]))
    return 0


def selftest():
    fails = []

    def want(what, got, right):
        if got != right:
            fails.append("%s: got %r, want %r" % (what, got, right))

    def report(when, page="https://example.org/", perf=0.99):
        return json.dumps({"fetchTime": when, "requestedUrl": page, "categories": {"performance": {"score": perf}, "seo": {"score": None}},
                           "audits": {"total-blocking-time": {"numericValue": 12.6}, "cumulative-layout-shift": {"numericValue": 0.0041}}})
    want("one line", line(report("t1")), "t1\thttps://example.org/\t0.99\t\t\t\t\t13\t0.004\t")
    want("as many fields as the head", line(report("t1")).count("\t"), HEAD.count("\t"))
    for bad in ("x", "[]", "{}"):
        try:
            line(bad)
            fails.append("no report was taken: %s" % bad)
        except ValueError:
            pass
    want("no line twice", joined(joined(None, ["b", "a"]), ["a", "c"]), HEAD + "\na\nb\nc\n")

    def packed(**files):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            for n, text in files.items():
                z.writestr(n.replace("__", "-").replace("_json", ".json"), text)
        return b.getvalue()
    now = datetime.datetime(2027, 1, 10, tzinfo=datetime.timezone.utc)
    sets = {1: ("2027-01-01T00:00:00Z", packed(lhr__1_json=report("old1"), manifest_json="[]")), 2: ("2027-01-09T00:00:00Z", packed(lhr__2_json=report("young"))),
            3: ("2027-01-02T00:00:00Z", packed(manifest_json="[]")), 4: ("2027-01-03T00:00:00Z", b"no zip")}
    asked = []

    def ask(path, method="GET"):
        asked.append((method, path.rsplit("artifacts", 1)[1]))
        if path.endswith("/zip"):
            return sets[int(path.split("/")[-2])][1]
        return json.dumps({"artifacts": [{"id": i, "name": SET, "created_at": c, "expired": False} for i, (c, _b) in sets.items()]}).encode()
    with tempfile.TemporaryDirectory() as d:
        far, near = os.path.join(d, "far.git"), os.path.join(d, "near")
        wbn.git("init", "-q", "--bare", far)
        wbn.git("init", "-q", near)
        wbn.git("remote", "add", "origin", far, cwd=near)
        here = os.path.join(near, FOLDER)
        os.makedirs(here)
        with open(os.path.join(here, "lhr-9.json"), "w", encoding="utf-8") as fh:
            fh.write(report("today"))
        got = keep(ask, "o/r", now, folder=here, cwd=near)
        want("two lines, one set deleted, two left", (got[0], got[1], [x.split()[0] for x in got[2]]), (2, 1, ["3", "4"]))
        want("only the set that was read is deleted", [p for m, p in asked if m == "DELETE"], ["/1"])
        table = wbn.git("show", REF + ":" + FILE, cwd=far).stdout.splitlines()
        want("the table", [r.split("\t")[0] for r in table], ["time", "old1", "today"])
        wbn.git("remote", "set-url", "origin", os.path.join(d, "gone.git"), cwd=near)
        asked.clear()
        try:
            keep(ask, "o/r", now, folder=here, cwd=near)
            fails.append("a table that could not be written was no error")
        except RuntimeError:
            pass
        want("nothing is deleted when the lines were not written", [p for m, p in asked if m == "DELETE"], [])
    if fails:
        print("keep_site_scores selftest: %d of its arms failed\n  %s" % (len(fails), "\n  ".join(fails)))
        return 1
    print("keep_site_scores selftest: every arm holds")
    return 0


if __name__ == "__main__":
    sys.exit(selftest() if "--selftest" in sys.argv[1:] else main())
